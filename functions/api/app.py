"""API Lambda behind API Gateway (HTTP API, Cognito JWT authorizer).

The user is ALWAYS taken from the verified token (claims.sub), never from the request,
so every read and write is scoped to the caller's own data.
"""
import json
import logging
import os
import re
import secrets
import time
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import ClientError

log = logging.getLogger()
log.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", os.environ.get("AWS_DEFAULT_REGION", "eu-west-3"))
BUCKET = os.environ["BUCKET_NAME"]
table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
s3 = boto3.client("s3", region_name=REGION, endpoint_url=f"https://s3.{REGION}.amazonaws.com",
                  config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))

MAX_BYTES = int(os.environ.get("MAX_UPLOAD_BYTES", str(5 * 1024 * 1024)))
DAILY_LIMIT = int(os.environ.get("DAILY_UPLOAD_LIMIT", "50"))
URL_TTL = 300  # presigned URLs live 5 minutes
CONTENT_TYPES = {"image/jpeg": "jpg", "image/png": "png", "application/pdf": "pdf"}
CATEGORIES = ["Groceries", "Food", "Transport", "Pharmacy", "Shopping", "Other"]
HOME_CURRENCY = os.environ.get("HOME_CURRENCY", "EGP")   # used when a receipt shows no currency
EDITABLE = {"store", "date", "total", "currency", "category"}
LIST_FIELDS = ["receiptId", "status", "store", "date", "total", "currency", "category",
               "reviewReasons", "duplicateOf", "updatedAt"]
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
RECEIPT_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


# ---------- plumbing ----------
def handler(event, context):
    route = event.get("routeKey", "")
    try:
        user = event["requestContext"]["authorizer"]["jwt"]["claims"]["sub"]
    except (KeyError, TypeError):
        return respond(401, {"error": "unauthorized"})
    try:
        fn = ROUTES.get(route)
        if fn is None:
            raise ApiError(404, "not found")
        return respond(200, fn(user, event))
    except ApiError as e:
        return respond(e.status, {"error": e.message})
    except Exception:
        log.exception("Unhandled error on %s", route)
        return respond(500, {"error": "internal error"})


def respond(status, body):
    return {"statusCode": status, "headers": {"Content-Type": "application/json"},
            "body": json.dumps(body, default=_json_default, ensure_ascii=False)}


def _json_default(o):
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else float(o)
    if isinstance(o, set):
        return list(o)
    raise TypeError(type(o))


def body_of(event):
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        import base64
        raw = base64.b64decode(raw).decode()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise ApiError(400, "body must be JSON")
    if not isinstance(data, dict):
        raise ApiError(400, "body must be a JSON object")
    return data


def receipt_id_from(event):
    rid = (event.get("pathParameters") or {}).get("id", "")
    if not RECEIPT_ID.match(rid):
        raise ApiError(400, "invalid receipt id")
    return rid


def query_param(event, name):
    return (event.get("queryStringParameters") or {}).get(name)


def pk(user):
    return f"USER#{user}"


# ---------- POST /uploads ----------
def create_upload(user, event):
    content_type = body_of(event).get("contentType", "")
    ext = CONTENT_TYPES.get(content_type)
    if not ext:
        raise ApiError(400, f"contentType must be one of {sorted(CONTENT_TYPES)}")
    use_quota(user)
    now = datetime.now(timezone.utc)
    receipt_id = now.strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(4)   # sortable + unique
    key = f"receipts/{user}/{receipt_id}.{ext}"
    post = s3.generate_presigned_post(
        Bucket=BUCKET, Key=key, ExpiresIn=URL_TTL,
        Fields={"Content-Type": content_type},
        Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, MAX_BYTES]],
    )
    return {"receiptId": receipt_id, "upload": post, "expiresIn": URL_TTL, "maxBytes": MAX_BYTES}


def use_quota(user):
    today = date.today().isoformat()
    try:
        table.update_item(
            Key={"PK": pk(user), "SK": f"QUOTA#{today}"},
            UpdateExpression="ADD uploads :one SET #ttl = :ttl",
            ConditionExpression="attribute_not_exists(uploads) OR uploads < :max",
            ExpressionAttributeNames={"#ttl": "ttl"},
            ExpressionAttributeValues={":one": 1, ":max": DAILY_LIMIT, ":ttl": int(time.time()) + 2 * 86400},
        )
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            raise ApiError(429, f"daily upload limit of {DAILY_LIMIT} reached")
        raise


# ---------- GET /receipts ----------
def list_receipts(user, event):
    month = query_param(event, "month")
    if month:
        if not MONTH.match(month):
            raise ApiError(400, "month must look like 2026-11")
        items = query_all(IndexName="GSI1",
                          KeyConditionExpression=Key("GSI1PK").eq(pk(user)) & Key("GSI1SK").begins_with(month))
    else:
        items = query_all(KeyConditionExpression=Key("PK").eq(pk(user)) & Key("SK").begins_with("RECEIPT#"))
    status = query_param(event, "status")
    if status:
        items = [i for i in items if i.get("status") == status.upper()]
    items.sort(key=lambda i: (i.get("date") or "", i["receiptId"]), reverse=True)
    return {"receipts": [{k: i[k] for k in LIST_FIELDS if k in i} for i in items], "count": len(items)}


def query_all(**kwargs):
    items, start = [], None
    while True:
        if start:
            kwargs["ExclusiveStartKey"] = start
        page = table.query(**kwargs)
        items += page.get("Items", [])
        start = page.get("LastEvaluatedKey")
        if not start:
            return items


# ---------- GET /receipts/{id} ----------
def get_receipt(user, event):
    item = load(user, receipt_id_from(event))
    item.pop("PK", None), item.pop("SK", None), item.pop("GSI1PK", None), item.pop("GSI1SK", None)
    if item.get("s3Key"):
        item["imageUrl"] = s3.generate_presigned_url(
            "get_object", Params={"Bucket": BUCKET, "Key": item["s3Key"]}, ExpiresIn=URL_TTL)
    return item


def load(user, rid):
    item = table.get_item(Key={"PK": pk(user), "SK": f"RECEIPT#{rid}"}).get("Item")
    if not item:
        raise ApiError(404, "receipt not found")   # same answer whether it's missing or someone else's
    return item


# ---------- PATCH /receipts/{id} ----------
def update_receipt(user, event):
    rid = receipt_id_from(event)
    changes = body_of(event)
    unknown = set(changes) - EDITABLE
    if unknown or not changes:
        raise ApiError(400, f"you can edit only: {sorted(EDITABLE)}")
    clean = validate_changes(changes)
    current = load(user, rid)
    if current.get("status") not in ("DONE", "NEEDS_REVIEW"):
        raise ApiError(409, f"a {current.get('status')} receipt can't be edited")

    names, values, sets = {}, {}, []
    for i, (field, value) in enumerate(clean.items()):
        names[f"#f{i}"], values[f":v{i}"] = field, value
        sets.append(f"#f{i} = :v{i}")
    new_date = clean.get("date", current.get("date"))
    if new_date:
        names["#g1"], names["#g2"] = "GSI1PK", "GSI1SK"
        values[":g1"], values[":g2"] = pk(user), f"{new_date}#{rid}"
        sets += ["#g1 = :g1", "#g2 = :g2"]
    names["#s"], names["#e"], names["#u"] = "status", "editedByUser", "updatedAt"
    values[":done"], values[":true"], values[":now"] = "DONE", True, datetime.now(timezone.utc).isoformat()
    sets += ["#s = :done", "#e = :true", "#u = :now"]   # a human checked it, so it's no longer "needs review"

    result = table.update_item(
        Key={"PK": pk(user), "SK": f"RECEIPT#{rid}"},
        UpdateExpression="SET " + ", ".join(sets) + " REMOVE reviewReasons",
        ConditionExpression="attribute_exists(PK)",
        ExpressionAttributeNames=names, ExpressionAttributeValues=values, ReturnValues="ALL_NEW",
    )["Attributes"]
    return {k: result[k] for k in LIST_FIELDS if k in result}


def validate_changes(changes):
    clean = {}
    if "store" in changes:
        store = str(changes["store"]).strip()
        if not 1 <= len(store) <= 100:
            raise ApiError(400, "store must be 1-100 characters")
        clean["store"] = store
    if "date" in changes:
        try:
            clean["date"] = date.fromisoformat(str(changes["date"])).isoformat()
        except ValueError:
            raise ApiError(400, "date must look like 2026-11-28")
    if "total" in changes:
        try:
            total = Decimal(str(changes["total"]))
        except InvalidOperation:
            raise ApiError(400, "total must be a number")
        if not Decimal("0") <= total <= Decimal("1000000") or total.as_tuple().exponent < -2:
            raise ApiError(400, "total must be between 0 and 1,000,000 with at most 2 decimals")
        clean["total"] = total
    if "currency" in changes:
        cur = str(changes["currency"]).upper()
        if not re.fullmatch(r"[A-Z]{3}", cur):
            raise ApiError(400, "currency must be a 3-letter code like EGP")
        clean["currency"] = cur
    if "category" in changes:
        if changes["category"] not in CATEGORIES:
            raise ApiError(400, f"category must be one of {CATEGORIES}")
        clean["category"] = changes["category"]
    return clean


# ---------- GET /summary ----------
# Totals are never added across currencies. The month's main currency (the one with the most
# receipts) gets the full breakdown; any other currencies are listed separately.
def summary(user, event):
    month = query_param(event, "month") or date.today().strftime("%Y-%m")
    if not MONTH.match(month):
        raise ApiError(400, "month must look like 2026-11")
    y, m = map(int, month.split("-"))
    prev = f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"
    return build_summary(month_totals(user, month), month_totals(user, prev), month, prev)


def build_summary(this, last, month, prev):
    currency = main_currency(this) or main_currency(last) or HOME_CURRENCY
    main = this.get(currency, empty_totals())
    previous = last.get(currency, empty_totals())["total"]
    change = None
    if previous:
        change = round((main["total"] - previous) / previous * 100, 1)
    others = sorted(({"currency": c, "total": v["total"], "receiptCount": v["receiptCount"]}
                     for c, v in this.items() if c != currency), key=lambda o: -o["total"])
    return {
        "month": month, "currency": currency, "total": main["total"], "byCategory": main["byCategory"],
        "receiptCount": sum(v["receiptCount"] for v in this.values()),
        "needsReviewCount": sum(v["needsReviewCount"] for v in this.values()),
        "previousMonth": prev, "previousTotal": previous, "changePercent": change,
        "otherCurrencies": others,
    }


def main_currency(per_currency):
    """Currency with the most receipts; ties go to the home currency, then the bigger total."""
    if not per_currency:
        return None
    return max(per_currency, key=lambda c: (per_currency[c]["receiptCount"], c == HOME_CURRENCY,
                                            per_currency[c]["total"]))


def empty_totals():
    return {"total": Decimal("0"), "byCategory": {c: Decimal("0") for c in CATEGORIES},
            "receiptCount": 0, "needsReviewCount": 0}


def month_totals(user, month):
    """Totals for one month, kept separate per currency: {"EGP": {...}, "USD": {...}}."""
    items = query_all(IndexName="GSI1",
                      KeyConditionExpression=Key("GSI1PK").eq(pk(user)) & Key("GSI1SK").begins_with(month))
    per = {}
    for i in items:
        if i.get("status") not in ("DONE", "NEEDS_REVIEW") or i.get("total") is None:
            continue
        bucket = per.setdefault(i.get("currency") or HOME_CURRENCY, empty_totals())
        cat = i.get("category") if i.get("category") in CATEGORIES else "Other"
        bucket["byCategory"][cat] += i["total"]
        bucket["total"] += i["total"]
        bucket["receiptCount"] += 1
        bucket["needsReviewCount"] += i["status"] == "NEEDS_REVIEW"
    return per


ROUTES = {
    "POST /uploads": create_upload,
    "GET /receipts": list_receipts,
    "GET /receipts/{id}": get_receipt,
    "PATCH /receipts/{id}": update_receipt,
    "GET /summary": summary,
}
