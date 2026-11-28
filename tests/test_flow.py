"""End-to-end processor flow against fake S3/DynamoDB (moto) and a stubbed Textract."""
import os
from unittest import mock

import boto3
import pytest
from moto import mock_aws

from conftest import load_lambda
from test_parser import SAMPLE

PNG = b"\x89PNG\r\n\x1a\n" + b"fake image bytes"


@pytest.fixture
def env():
    os.environ.update(TABLE_NAME="receiptflow", AWS_DEFAULT_REGION="eu-west-3",
                      AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x")
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket="test-bucket", CreateBucketConfiguration={"LocationConstraint": "eu-west-3"})
        boto3.client("dynamodb").create_table(
            TableName="receiptflow", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}])
        app = load_lambda("processor")
        app.DAILY_LIMIT = 200
        app.textract = mock.MagicMock()
        app.textract.analyze_expense.return_value = SAMPLE
        yield app, s3, boto3.resource("dynamodb").Table("receiptflow")


def get(table, rid):
    return table.get_item(Key={"PK": "USER#u1", "SK": f"RECEIPT#{rid}"})["Item"]


def test_receipt_goes_to_needs_review(env):
    app, s3, table = env
    s3.put_object(Bucket="test-bucket", Key="receipts/u1/r1.png", Body=PNG)
    app.process_receipt("test-bucket", "receipts/u1/r1.png")
    item = get(table, "r1")
    assert item["status"] == "NEEDS_REVIEW" and str(item["total"]) == "16.03"
    assert item["GSI1SK"] == "2025-11-24#r1"


def test_duplicate_is_caught_and_retry_is_not(env):
    app, s3, table = env
    for k in ("r1", "r2"):
        s3.put_object(Bucket="test-bucket", Key=f"receipts/u1/{k}.png", Body=PNG)
    app.process_receipt("test-bucket", "receipts/u1/r1.png")
    app.process_receipt("test-bucket", "receipts/u1/r1.png")            # SQS retry of same upload
    assert get(table, "r1")["status"] == "NEEDS_REVIEW"
    app.process_receipt("test-bucket", "receipts/u1/r2.png")            # same image, new upload
    assert get(table, "r2")["status"] == "DUPLICATE" and get(table, "r2")["duplicateOf"] == "r1"
    assert app.textract.analyze_expense.call_count == 2         # duplicate never hit Textract


def test_fake_file_rejected(env):
    app, s3, table = env
    s3.put_object(Bucket="test-bucket", Key="receipts/u1/bad.png", Body=b"not an image")
    app.process_receipt("test-bucket", "receipts/u1/bad.png")
    assert get(table, "bad")["status"] == "REJECTED"


def test_textract_error_raises_for_retry(env):
    app, s3, table = env
    s3.put_object(Bucket="test-bucket", Key="receipts/u1/broken.png", Body=PNG)
    app.textract.analyze_expense.side_effect = Exception("UnsupportedDocumentException")
    with pytest.raises(Exception):
        app.process_receipt("test-bucket", "receipts/u1/broken.png")
    assert get(table, "broken")["status"] == "PROCESSING"


def test_fallback_used_when_no_total(env):
    app, s3, table = env
    s3.put_object(Bucket="test-bucket", Key="receipts/u1/ar.png", Body=PNG)
    app.textract.analyze_expense.return_value = {"ExpenseDocuments": [{"SummaryFields": []}]}
    app.textract.detect_document_text.return_value = {"Blocks": [
        {"BlockType": "LINE", "Text": t} for t in ["صيدلية النور", "٢٤/١١/٢٠٢٥", "الإجمالي ١٢٠٫٥٠"]]}
    app.process_receipt("test-bucket", "receipts/u1/ar.png")
    item = get(table, "ar")
    assert item["source"] == "text_fallback" and str(item["total"]) == "120.50"
    assert item["status"] == "NEEDS_REVIEW" and item["store"] == "صيدلية النور"


def test_category_assigned(env):
    app, s3, table = env
    s3.put_object(Bucket="test-bucket", Key="receipts/u1/c1.png", Body=PNG)
    app.textract.analyze_expense.return_value = {"ExpenseDocuments": [{"SummaryFields": [
        {"Type": {"Text": "VENDOR_NAME"}, "ValueDetection": {"Text": "Carrefour Maadi", "Confidence": 99}},
        {"Type": {"Text": "TOTAL"}, "ValueDetection": {"Text": "EGP 540.00", "Confidence": 99}},
        {"Type": {"Text": "INVOICE_RECEIPT_DATE"}, "ValueDetection": {"Text": "20/11/2026", "Confidence": 99}}]}]}
    app.process_receipt("test-bucket", "receipts/u1/c1.png")
    item = get(table, "c1")
    assert item["category"] == "Groceries" and item["status"] == "DONE" and item["currency"] == "EGP"


def test_last_attempt_marks_failed(env):
    app, s3, table = env
    s3.put_object(Bucket="test-bucket", Key="receipts/u1/bad2.png", Body=PNG)
    app.textract.analyze_expense.side_effect = Exception("UnsupportedDocumentException")
    body = '{"Records":[{"eventTime":"2026-11-28T10:00:00.000Z","s3":{"bucket":{"name":"test-bucket"},"object":{"key":"receipts/u1/bad2.png"}}}]}'
    msg = {"messageId": "m1", "body": body, "attributes": {"ApproximateReceiveCount": "2"}}
    assert app.handler({"Records": [msg]}, None) == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
    assert get(table, "bad2")["status"] == "PROCESSING"            # not the last try yet
    msg["attributes"]["ApproximateReceiveCount"] = "3"
    assert app.handler({"Records": [msg]}, None) == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
    assert get(table, "bad2")["status"] == "FAILED"                # last try: user sees it failed


def test_metrics_are_emitted(env, capsys):
    app, s3, table = env
    s3.put_object(Bucket="test-bucket", Key="receipts/u1/m1.png", Body=PNG)
    body = '{"Records":[{"eventTime":"2026-11-28T10:00:00.000Z","s3":{"bucket":{"name":"test-bucket"},"object":{"key":"receipts/u1/m1.png"}}}]}'
    app.handler({"Records": [{"messageId": "x", "body": body, "attributes": {"ApproximateReceiveCount": "1"}}]}, None)
    out = capsys.readouterr().out
    assert '"Status": "NEEDS_REVIEW"' in out and '"EndToEndSeconds"' in out


def test_daily_limit_caps_textract(env):
    app, s3, table = env
    app.DAILY_LIMIT = 2
    for i in range(3):
        s3.put_object(Bucket="test-bucket", Key=f"receipts/u1/d{i}.png", Body=PNG + bytes([i]))
        app.process_receipt("test-bucket", f"receipts/u1/d{i}.png")
    assert app.textract.analyze_expense.call_count == 2                # third receipt never reached Textract
    third = get(table, "d2")
    assert third["status"] == "NEEDS_REVIEW" and third["reviewReasons"] == ["daily_limit_reached"]
    hash_items = table.scan(FilterExpression="begins_with(PK, :h)", ExpressionAttributeValues={":h": "HASH#"})["Items"]
    assert len(hash_items) == 2                                        # hash released: re-upload works tomorrow


def test_retry_does_not_use_budget_twice(env):
    app, s3, table = env
    app.DAILY_LIMIT = 1
    assert app.use_daily_budget("r1") is True
    assert app.use_daily_budget("r1") is True                          # SQS retry of the same receipt
    assert app.use_daily_budget("r2") is False                         # a new receipt is over the limit


def test_fallback_drops_unreliable_expense_items(env):
    app, s3, table = env
    s3.put_object(Bucket="test-bucket", Key="receipts/u1/eg.png", Body=PNG + b"eg")
    def f(t, text):
        return {"Type": {"Text": t}, "ValueDetection": {"Text": text, "Confidence": 90}}
    app.textract.analyze_expense.return_value = {"ExpenseDocuments": [{
        "SummaryFields": [f("VENDOR_NAME", "اسواق القصر"), f("INVOICE_RECEIPT_DATE", "2026/11/17"),
                          f("SUBTOTAL", "13.13"), f("TOTAL", "0.00")],
        "LineItemGroups": [{"LineItems": [{"LineItemExpenseFields": [f("ITEM", "15gs 4 was"), f("PRICE", "11.00")]}]}]}]}
    from test_parser import EGYPT_RECEIPT
    app.textract.detect_document_text.return_value = {"Blocks": [{"BlockType": "LINE", "Text": t} for t in EGYPT_RECEIPT]}
    app.process_receipt("test-bucket", "receipts/u1/eg.png")
    item = get(table, "eg")
    assert str(item["total"]) == "94.50" and item["source"] == "text_fallback"
    assert item["store"] == "اسواق القصر" and item["date"] == "2026-11-17"
    assert "items" not in item and "subtotal" not in item     # garbage from AnalyzeExpense dropped
