"""Processor Lambda: SQS (S3 upload events) -> checks -> Textract -> DynamoDB.

Receipt statuses: PROCESSING -> DONE | NEEDS_REVIEW | DUPLICATE | REJECTED
A message that keeps failing (e.g. Textract can't read the file) is retried by SQS
and moves to the dead-letter queue after 3 attempts.
"""
import hashlib
import json
import logging
import os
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
MAX_BYTES = int(os.environ.get("MAX_UPLOAD_BYTES", str(5 * 1024 * 1024)))
ALLOWED = {".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff", ".png": b"\x89PNG", ".pdf": b"%PDF"}


def handler(event, context):
    failures = []
    for message in event["Records"]:
        try:
            process_message(message)
        except Exception:
            log.exception("Failed message %s", message["messageId"])
            failures.append({"itemIdentifier": message["messageId"]})  # only this one is retried
    return {"batchItemFailures": failures}


def process_message(message):
    body = json.loads(message["body"])
    if body.get("Event") == "s3:TestEvent":
        return
    for record in body.get("Records", []):
        process_receipt(record["s3"]["bucket"]["name"], unquote_plus(record["s3"]["object"]["key"]))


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


def extract(bucket, key):
    doc = {"S3Object": {"Bucket": bucket, "Name": key}}
    data = parse_expense(textract.analyze_expense(Document=doc))
    if data is None or data["total"] is None:
        lines = [b["Text"] for b in textract.detect_document_text(Document=doc)["Blocks"]
                 if b["BlockType"] == "LINE"]
        fallback = parse_text_lines(lines)
        if data is None or fallback["total"] is not None:
            # keep anything AnalyzeExpense did find (e.g. the date) and fill the gaps
            data = {**fallback, **{k: v for k, v in (data or {}).items()
                                   if v not in (None, [], {}) and k not in ("source", "min_confidence")}}
            data["source"] = "text_fallback"
    return data


def process_receipt(bucket, key):
    parts = key.split("/")                      # receipts/<userId>/<receiptId>.<ext>
    if len(parts) != 3 or not parts[2]:
        log.warning("Skipping unexpected key %s", key)
        return
    user_id, receipt_id = parts[1], os.path.splitext(parts[2])[0]

    obj = s3.get_object(Bucket=bucket, Key=key)
    body = obj["Body"].read(MAX_BYTES + 1)
    reason = check_upload(key, obj["ContentLength"], body[:8])
    if reason:
        save(user_id, receipt_id, s3Key=key, status="REJECTED", reviewReasons=[reason])
        log_event("receipt_rejected", receiptId=receipt_id, reason=reason)
        return                                  # permanent problem: don't retry

    digest = hashlib.sha256(body).hexdigest()
    original = claim_hash(user_id, digest, receipt_id)
    if original:
        save(user_id, receipt_id, s3Key=key, status="DUPLICATE", duplicateOf=original, imageHash=digest)
        log_event("receipt_duplicate", receiptId=receipt_id, duplicateOf=original)
        return                                  # no Textract call, no double counting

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
