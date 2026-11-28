"""Processor Lambda: SQS (S3 upload events) -> Textract AnalyzeExpense -> DynamoDB."""
import json
import logging
import os
from datetime import datetime, timezone
from urllib.parse import unquote_plus

import boto3

from receipt_parser import parse_expense

log = logging.getLogger()
log.setLevel(logging.INFO)

textract = boto3.client("textract")
table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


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
    if body.get("Event") == "s3:TestEvent":   # S3 sends this once when the notification is created
        return
    for record in body.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(record["s3"]["object"]["key"])
        process_receipt(bucket, key)


def process_receipt(bucket, key):
    # key format: receipts/<userId>/<receiptId>.<ext>
    parts = key.split("/")
    if len(parts) != 3:
        log.warning("Skipping unexpected key %s", key)
        return
    user_id = parts[1]
    receipt_id = parts[2].rsplit(".", 1)[0]

    response = textract.analyze_expense(Document={"S3Object": {"Bucket": bucket, "Name": key}})
    data = parse_expense(response)
    if data is None:
        raise ValueError(f"Textract returned no expense document for {key}")

    now = datetime.now(timezone.utc)
    sort_date = data["date"] or now.date().isoformat()
    item = {
        "PK": f"USER#{user_id}",
        "SK": f"RECEIPT#{sort_date}#{receipt_id}",
        "receiptId": receipt_id,
        "s3Key": key,
        "store": data["store"],
        "date": data["date"],
        "dateRaw": data["date_raw"],
        "total": data["total"],
        "subtotal": data["subtotal"],
        "tax": data["tax"],
        "currency": data["currency"],
        "confidence": data["confidence"],
        "minConfidence": data["min_confidence"],
        "items": data["items"],
        "status": "DONE",
        "processedAt": now.isoformat(),
    }
    item = {k: v for k, v in item.items() if v not in (None, [], {})}
    table.put_item(Item=item)
    log.info(json.dumps({"event": "receipt_saved", "receiptId": receipt_id,
                         "store": data["store"], "total": str(data["total"])}))
