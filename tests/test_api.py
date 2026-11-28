"""API Lambda against fake S3/DynamoDB (moto). Events mimic API Gateway HTTP API payload v2."""
import json
import os
from decimal import Decimal

import boto3
import pytest
from moto import mock_aws

from conftest import load_lambda


@pytest.fixture
def api():
    os.environ.update(TABLE_NAME="receiptflow", BUCKET_NAME="rf-bucket", AWS_DEFAULT_REGION="eu-west-3",
                      AWS_REGION="eu-west-3", AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x",
                      DAILY_UPLOAD_LIMIT="3")
    with mock_aws():
        boto3.client("s3").create_bucket(Bucket="rf-bucket",
                                         CreateBucketConfiguration={"LocationConstraint": "eu-west-3"})
        ddb = boto3.client("dynamodb")
        ddb.create_table(
            TableName="receiptflow", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK", "GSI1PK", "GSI1SK")],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            GlobalSecondaryIndexes=[{"IndexName": "GSI1", "Projection": {"ProjectionType": "ALL"},
                                     "KeySchema": [{"AttributeName": "GSI1PK", "KeyType": "HASH"},
                                                   {"AttributeName": "GSI1SK", "KeyType": "RANGE"}]}])
        table = boto3.resource("dynamodb").Table("receiptflow")
        for user, rid, d, total, cat, status in [
            ("alice", "r1", "2026-11-03", "120.50", "Groceries", "DONE"),
            ("alice", "r2", "2026-11-20", "45.00", "Food", "NEEDS_REVIEW"),
            ("alice", "r3", "2026-10-15", "100.00", "Groceries", "DONE"),
            ("bob", "b1", "2026-11-05", "999.00", "Shopping", "DONE"),
        ]:
            table.put_item(Item={"PK": f"USER#{user}", "SK": f"RECEIPT#{rid}", "receiptId": rid, "date": d,
                                 "GSI1PK": f"USER#{user}", "GSI1SK": f"{d}#{rid}", "total": Decimal(total),
                                 "category": cat, "status": status, "store": "Shop", "currency": "EGP",
                                 "s3Key": f"receipts/{user}/{rid}.png",
                                 **({"reviewReasons": ["low_confidence_vendor_name"]} if status == "NEEDS_REVIEW" else {})})
        table.put_item(Item={"PK": "USER#alice", "SK": "RECEIPT#dup", "receiptId": "dup",
                             "status": "DUPLICATE", "duplicateOf": "r1"})
        yield load_lambda("api"), table


def call(app, route, user="alice", body=None, path=None, query=None):
    event = {"routeKey": route, "pathParameters": path, "queryStringParameters": query,
             "body": json.dumps(body) if body is not None else None,
             "requestContext": {"authorizer": {"jwt": {"claims": {"sub": user}}}}}
    res = app.handler(event, None)
    return res["statusCode"], json.loads(res["body"])


def test_no_token_is_rejected(api):
    app, _ = api
    res = app.handler({"routeKey": "GET /receipts", "requestContext": {}}, None)
    assert res["statusCode"] == 401


def test_create_upload_returns_presigned_post(api):
    app, _ = api
    code, body = call(app, "POST /uploads", body={"contentType": "image/png"})
    assert code == 200
    assert body["upload"]["fields"]["key"] == f"receipts/alice/{body['receiptId']}.png"
    assert body["upload"]["url"].startswith("https://rf-bucket.s3.eu-west-3.amazonaws.com")


def test_upload_rejects_bad_type_and_enforces_daily_limit(api):
    app, _ = api
    assert call(app, "POST /uploads", body={"contentType": "text/html"})[0] == 400
    for _ in range(3):
        assert call(app, "POST /uploads", body={"contentType": "image/jpeg"})[0] == 200
    assert call(app, "POST /uploads", body={"contentType": "image/jpeg"})[0] == 429


def test_list_is_scoped_to_user_and_sorted(api):
    app, _ = api
    code, body = call(app, "GET /receipts")
    assert code == 200
    assert [r["receiptId"] for r in body["receipts"]] == ["r2", "r1", "r3", "dup"]
    assert all(r["receiptId"] != "b1" for r in body["receipts"])


def test_list_by_month_and_status(api):
    app, _ = api
    assert [r["receiptId"] for r in call(app, "GET /receipts", query={"month": "2026-11"})[1]["receipts"]] == ["r2", "r1"]
    assert [r["receiptId"] for r in call(app, "GET /receipts", query={"status": "needs_review"})[1]["receipts"]] == ["r2"]
    assert call(app, "GET /receipts", query={"month": "2026-13"})[0] == 400


def test_get_receipt_has_image_url_and_no_keys(api):
    app, _ = api
    code, body = call(app, "GET /receipts/{id}", path={"id": "r1"})
    assert code == 200 and "imageUrl" in body and "PK" not in body


def test_cannot_read_other_users_receipt(api):
    app, _ = api
    assert call(app, "GET /receipts/{id}", user="alice", path={"id": "b1"})[0] == 404


def test_edit_clears_review_and_moves_date(api):
    app, table = api
    code, body = call(app, "PATCH /receipts/{id}", path={"id": "r2"},
                      body={"store": "Costa Coffee", "total": "47.25", "date": "2026-11-21"})
    assert code == 200 and body["status"] == "DONE" and body["total"] == 47.25
    item = table.get_item(Key={"PK": "USER#alice", "SK": "RECEIPT#r2"})["Item"]
    assert "reviewReasons" not in item and item["GSI1SK"] == "2026-11-21#r2" and item["editedByUser"]


def test_edit_validation(api):
    app, _ = api
    assert call(app, "PATCH /receipts/{id}", path={"id": "r1"}, body={"status": "DONE"})[0] == 400
    assert call(app, "PATCH /receipts/{id}", path={"id": "r1"}, body={"total": "abc"})[0] == 400
    assert call(app, "PATCH /receipts/{id}", path={"id": "r1"}, body={"total": "1.234"})[0] == 400
    assert call(app, "PATCH /receipts/{id}", path={"id": "r1"}, body={"category": "Cars"})[0] == 400
    assert call(app, "PATCH /receipts/{id}", path={"id": "r1"}, body={"date": "28/11/2026"})[0] == 400
    assert call(app, "PATCH /receipts/{id}", path={"id": "dup"}, body={"total": "1"})[0] == 409
    assert call(app, "PATCH /receipts/{id}", user="alice", path={"id": "b1"}, body={"total": "1"})[0] == 404


def test_summary(api):
    app, _ = api
    code, body = call(app, "GET /summary", query={"month": "2026-11"})
    assert code == 200
    assert body["total"] == 165.5 and body["receiptCount"] == 2 and body["needsReviewCount"] == 1
    assert body["byCategory"]["Groceries"] == 120.5 and body["byCategory"]["Food"] == 45
    assert body["previousTotal"] == 100 and body["changePercent"] == 65.5
    assert body["currency"] == "EGP" and body["otherCurrencies"] == []


def test_summary_never_adds_currencies(api):
    app, table = api
    for rid, total, cur in [("u1", "10.00", "USD"), ("e1", "14281.01", None)]:
        item = {"PK": "USER#carol", "SK": f"RECEIPT#{rid}", "receiptId": rid, "date": "2026-11-28",
                "GSI1PK": "USER#carol", "GSI1SK": f"2026-11-28#{rid}", "total": Decimal(total),
                "category": "Food", "status": "DONE"}
        if cur:
            item["currency"] = cur
        table.put_item(Item=item)
    code, body = call(app, "GET /summary", user="carol", query={"month": "2026-11"})
    assert code == 200
    assert body["currency"] == "EGP" and body["total"] == 14281.01          # not 14291.01
    assert body["otherCurrencies"] == [{"currency": "USD", "total": 10, "receiptCount": 1}]
    assert body["receiptCount"] == 2


def test_unknown_route(api):
    app, _ = api
    assert call(app, "DELETE /receipts/{id}", path={"id": "r1"})[0] == 404
