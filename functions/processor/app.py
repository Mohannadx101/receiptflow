"""Processor Lambda: SQS (S3 upload events) -> checks -> Textract -> DynamoDB.

Receipt statuses: PROCESSING -> DONE | NEEDS_REVIEW | DUPLICATE | REJECTED | FAILED
A message that keeps failing (e.g. Textract can't read the file) is retried by SQS.
On the last attempt the receipt is marked FAILED, and SQS moves the message to the
dead-letter queue, where it stays for inspection (and the DLQ alarm fires).
"""
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import unquote_plus

import boto3
from botocore.exceptions import ClientError

from categories import categorize
from receipt_parser import parse_expense, parse_text_lines, review_reasons

log = logging.getLogger()
log.setLevel(logging.INFO)

s3 = boto3.client("s3")
textract = boto3.client("textract")
ddb = boto3.client("dynamodb")
table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])

THRESHOLD = Decimal(os.environ.get("CONFIDENCE_THRESHOLD", "85"))
MAX_RECEIVES = int(os.environ.get("MAX_RECEIVE_COUNT", "3"))
DAILY_LIMIT = int(os.environ.get("DAILY_TEXTRACT_LIMIT", "200"))   # whole-app cap on receipts read per day
MAX_BYTES = int(os.environ.get("MAX_UPLOAD_BYTES", str(5 * 1024 * 1024)))
ALLOWED = {".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff", ".png": b"\x89PNG", ".pdf": b"%PDF"}


def handler(event, context):
    failures = []
    for message in event["Records"]:
        try:
            process_message(message)
        except Exception as err:
            log.exception("Failed message %s", message["messageId"])
            attempt = int(message.get("attributes", {}).get("ApproximateReceiveCount", "1"))
            if attempt >= MAX_RECEIVES:
                mark_failed(message, err)              # last try: tell the user instead of "Reading..." forever
            failures.append({"itemIdentifier": message["messageId"]})  # only this one is retried
    return {"batchItemFailures": failures}


def receipt_keys(message):
    """(bucket, key) pairs inside an SQS message that carries an S3 event."""
    try:
        body = json.loads(message["body"])
        return [(r["s3"]["bucket"]["name"], unquote_plus(r["s3"]["object"]["key"])) for r in body.get("Records", [])]
    except (ValueError, KeyError, TypeError):
        return []


def mark_failed(message, err):
    for _, key in receipt_keys(message):
        parts = key.split("/")
        if len(parts) != 3:
            continue
        user_id, receipt_id = parts[1], os.path.splitext(parts[2])[0]
        try:
            table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": f"RECEIPT#{receipt_id}"},
                UpdateExpression="SET #s = :f, failureReason = :r, updatedAt = :t, s3Key = :k, receiptId = :id",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":f": "FAILED", ":r": type(err).__name__, ":k": key, ":id": receipt_id,
                                           ":t": datetime.now(timezone.utc).isoformat()},
            )
            metric("Receipts", Status="FAILED")
            log_event("receipt_failed", receiptId=receipt_id, error=type(err).__name__)
        except Exception:
            log.exception("Could not mark %s as FAILED", key)


def metric(name, value=1, unit="Count", **dimensions):
    """Publish a custom CloudWatch metric through a log line (Embedded Metric Format, no API call)."""
    print(json.dumps({
        "_aws": {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [{
            "Namespace": "ReceiptFlow", "Dimensions": [list(dimensions)],
            "Metrics": [{"Name": name, "Unit": unit}]}]},
        name: value, **dimensions,
    }))


def process_message(message):
    body = json.loads(message["body"])
    if body.get("Event") == "s3:TestEvent":
        return
    for record in body.get("Records", []):
        status = process_receipt(record["s3"]["bucket"]["name"], unquote_plus(record["s3"]["object"]["key"]))
        if status:
            metric("Receipts", Status=status)
            uploaded = record.get("eventTime")
            if uploaded and status in ("DONE", "NEEDS_REVIEW"):
                started = datetime.fromisoformat(uploaded.replace("Z", "+00:00"))
                seconds = (datetime.now(timezone.utc) - started).total_seconds()
                metric("EndToEndSeconds", round(seconds, 2), unit="Seconds", Pipeline="receipts")


def log_event(name, **fields):
    log.info(json.dumps({"event": name, **{k: str(v) for k, v in fields.items()}}))


def save(user_id, receipt_id, **attrs):
    now = datetime.now(timezone.utc).isoformat()
    item = {"PK": f"USER#{user_id}", "SK": f"RECEIPT#{receipt_id}", "receiptId": receipt_id,
            "updatedAt": now, **attrs}
    if attrs.get("date"):
        item["GSI1PK"] = f"USER#{user_id}"
        item["GSI1SK"] = f"{attrs['date']}#{receipt_id}"
    table.put_item(Item={k: v for k, v in item.items() if v not in (None, [], {})})


def check_upload(key, size, head_bytes):
    """Return a rejection reason, or None if the file looks like a valid receipt."""
    ext = os.path.splitext(key)[1].lower()
    if ext not in ALLOWED:
        return f"unsupported_type{ext or '_none'}"
    if size > MAX_BYTES:
        return "too_large"
    if not head_bytes.startswith(ALLOWED[ext]):
        return "content_does_not_match_type"
    return None


def claim_hash(user_id, digest, receipt_id):
    """Record this image's hash. Returns the receiptId of an earlier upload if it's a duplicate."""
    try:
        ddb.put_item(
            TableName=table.name,
            Item={"PK": {"S": f"HASH#{digest}"}, "SK": {"S": f"USER#{user_id}"},
                  "receiptId": {"S": receipt_id}},
            ConditionExpression="attribute_not_exists(PK)",
            ReturnValuesOnConditionCheckFailure="ALL_OLD",
        )
        return None
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        original = e.response.get("Item", {}).get("receiptId", {}).get("S")
        return None if original == receipt_id else original   # same id = SQS retry, not a duplicate


def use_daily_budget(receipt_id):
    """Count this receipt against the app-wide daily Textract limit. False when the limit is reached.

    Caps the bill no matter how many accounts exist: at most DAILY_LIMIT receipts are read per day.
    A retry of the same receipt is not counted twice.
    """
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        ddb.update_item(
            TableName=table.name,
            Key={"PK": {"S": "GLOBAL#textract"}, "SK": {"S": f"DAY#{today}"}},
            UpdateExpression="ADD calls :one, receipts :id SET #ttl = :ttl",
            ConditionExpression="(attribute_not_exists(calls) OR calls < :max) AND NOT contains(receipts, :rid)",
            ExpressionAttributeNames={"#ttl": "ttl"},
            ExpressionAttributeValues={":one": {"N": "1"}, ":max": {"N": str(DAILY_LIMIT)},
                                       ":id": {"SS": [receipt_id]}, ":rid": {"S": receipt_id},
                                       ":ttl": {"N": str(int(time.time()) + 3 * 86400)}},
            ReturnValuesOnConditionCheckFailure="ALL_OLD",
        )
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        old = e.response.get("Item", {})
        return receipt_id in old.get("receipts", {}).get("SS", [])   # already counted = SQS retry, let it through


def extract(bucket, key):
    doc = {"S3Object": {"Bucket": bucket, "Name": key}}
    data = parse_expense(textract.analyze_expense(Document=doc))
    if data is None or not data["total"]:            # no total, or a 0.00 total, means it couldn't read it
        lines = [b["Text"] for b in textract.detect_document_text(Document=doc)["Blocks"]
                 if b["BlockType"] == "LINE"]
        fallback = parse_text_lines(lines)
        if data is None or fallback["total"] is not None:
            # When AnalyzeExpense misses the total, its line items and subtotal are unreliable too.
            # Keep only the store, date and currency it found, and take everything else from the fallback.
            kept = {k: v for k, v in (data or {}).items()
                    if k in ("store", "date", "date_raw", "currency") and v not in (None, "")}
            data = {**fallback, **kept, "source": "text_fallback"}
    return data


def process_receipt(bucket, key):
    parts = key.split("/")                      # receipts/<userId>/<receiptId>.<ext>
    if len(parts) != 3 or not parts[2]:
        log.warning("Skipping unexpected key %s", key)
        return None
    user_id, receipt_id = parts[1], os.path.splitext(parts[2])[0]

    obj = s3.get_object(Bucket=bucket, Key=key)
    body = obj["Body"].read(MAX_BYTES + 1)
    reason = check_upload(key, obj["ContentLength"], body[:8])
    if reason:
        save(user_id, receipt_id, s3Key=key, status="REJECTED", reviewReasons=[reason])
        log_event("receipt_rejected", receiptId=receipt_id, reason=reason)
        return "REJECTED"                       # permanent problem: don't retry

    digest = hashlib.sha256(body).hexdigest()
    original = claim_hash(user_id, digest, receipt_id)
    if original:
        save(user_id, receipt_id, s3Key=key, status="DUPLICATE", duplicateOf=original, imageHash=digest)
        log_event("receipt_duplicate", receiptId=receipt_id, duplicateOf=original)
        return "DUPLICATE"                      # no Textract call, no double counting

    if not use_daily_budget(receipt_id):
        # Free the image hash so the same photo can be uploaded again tomorrow
        ddb.delete_item(TableName=table.name, Key={"PK": {"S": f"HASH#{digest}"}, "SK": {"S": f"USER#{user_id}"}})
        save(user_id, receipt_id, s3Key=key, status="NEEDS_REVIEW", reviewReasons=["daily_limit_reached"],
             category="Other")
        metric("DailyLimitHit", Pipeline="receipts")
        log_event("daily_limit_reached", receiptId=receipt_id, limit=DAILY_LIMIT)
        return "NEEDS_REVIEW"

    save(user_id, receipt_id, s3Key=key, status="PROCESSING", imageHash=digest)
    data = extract(bucket, key)                 # Textract errors raise -> SQS retry -> DLQ
    reasons = review_reasons(data, THRESHOLD)
    status = "NEEDS_REVIEW" if reasons else "DONE"
    save(user_id, receipt_id, s3Key=key, imageHash=digest, status=status, reviewReasons=reasons,
         store=data["store"], date=data["date"], dateRaw=data.get("date_raw"), total=data["total"],
         subtotal=data.get("subtotal"), tax=data.get("tax"), currency=data.get("currency"),
         confidence=data.get("confidence"), minConfidence=data.get("min_confidence"),
         items=data.get("items"), source=data["source"], category=categorize(data["store"]))
    log_event("receipt_saved", receiptId=receipt_id, status=status, store=data["store"],
              total=data["total"], reasons=",".join(reasons))
    return status
