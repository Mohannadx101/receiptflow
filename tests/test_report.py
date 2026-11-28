"""Monthly report Lambda against fake DynamoDB, Cognito and SES (moto)."""
import os
from datetime import date
from decimal import Decimal

import boto3
import pytest
from moto import mock_aws

from conftest import load_lambda


@pytest.fixture
def report():
    os.environ.update(TABLE_NAME="receiptflow", AWS_DEFAULT_REGION="eu-west-3", AWS_ACCESS_KEY_ID="x",
                      AWS_SECRET_ACCESS_KEY="x", SENDER_EMAIL="me@example.com", WEBSITE_URL="https://d1.cloudfront.net")
    with mock_aws():
        idp = boto3.client("cognito-idp")
        pool = idp.create_user_pool(PoolName="p", UsernameAttributes=["email"])["UserPool"]["Id"]
        os.environ["USER_POOL_ID"] = pool
        subs = {}
        for email in ("me@example.com", "quiet@example.com"):
            u = idp.admin_create_user(UserPoolId=pool, Username=email,
                                      UserAttributes=[{"Name": "email", "Value": email}], MessageAction="SUPPRESS")
            idp.admin_set_user_password(UserPoolId=pool, Username=email, Password="Passw0rd!x", Permanent=True)
            subs[email] = {a["Name"]: a["Value"] for a in u["User"]["Attributes"]}["sub"]
        boto3.client("ses").verify_email_identity(EmailAddress="me@example.com")
        boto3.client("dynamodb").create_table(
            TableName="receiptflow", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK", "GSI1PK", "GSI1SK")],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            GlobalSecondaryIndexes=[{"IndexName": "GSI1", "Projection": {"ProjectionType": "ALL"},
                                     "KeySchema": [{"AttributeName": "GSI1PK", "KeyType": "HASH"},
                                                   {"AttributeName": "GSI1SK", "KeyType": "RANGE"}]}])
        table = boto3.resource("dynamodb").Table("receiptflow")
        me = subs["me@example.com"]
        for rid, d, total, cat, status in [("a", "2026-11-03", "800", "Groceries", "DONE"),
                                           ("b", "2026-11-09", "200", "Food", "NEEDS_REVIEW"),
                                           ("c", "2026-11-10", "999", "Food", "FAILED"),
                                           ("d", "2026-10-02", "800", "Groceries", "DONE")]:
            table.put_item(Item={"PK": f"USER#{me}", "SK": f"RECEIPT#{rid}", "receiptId": rid, "date": d,
                                 "GSI1PK": f"USER#{me}", "GSI1SK": f"{d}#{rid}", "total": Decimal(total),
                                 "category": cat, "status": status, "currency": "EGP"})
        yield load_lambda("report"), me


def test_previous_month():
    os.environ.setdefault("TABLE_NAME", "t")
    os.environ.setdefault("USER_POOL_ID", "p")
    os.environ.setdefault("SENDER_EMAIL", "s@e.com")
    os.environ.setdefault("AWS_DEFAULT_REGION", "eu-west-3")
    app = load_lambda("report")
    assert app.previous_month(date(2026, 1, 1)) == "2025-12"
    assert app.previous_month(date(2026, 12, 1)) == "2026-11"


def test_report_numbers(report):
    app, me = report
    r = app.build_report(me, "2026-11")
    assert r["total"] == Decimal("1000") and r["receiptCount"] == 2 and r["needsReviewCount"] == 1
    assert r["byCategory"]["Food"] == Decimal("200") and r["changePercent"] == 25.0


def test_email_text(report):
    app, me = report
    subject, text, body = app.render(app.build_report(me, "2026-11"))
    assert subject == "ReceiptFlow: EGP 1,000.00 spent in November 2026"
    assert "25.0% more than October 2026." in text
    assert "1 receipt still needs a quick check." in text
    assert "https://d1.cloudfront.net" in body


def test_report_keeps_currencies_apart(report):
    app, me = report
    table = boto3.resource("dynamodb").Table("receiptflow")
    table.put_item(Item={"PK": f"USER#{me}", "SK": "RECEIPT#usd", "receiptId": "usd", "date": "2026-11-20",
                         "GSI1PK": f"USER#{me}", "GSI1SK": "2026-11-20#usd", "total": Decimal("10"),
                         "category": "Food", "status": "DONE", "currency": "USD"})
    r = app.build_report(me, "2026-11")
    assert r["currency"] == "EGP" and r["total"] == Decimal("1000")
    assert r["otherCurrencies"] == [("USD", Decimal("10"))]
    subject, text, _ = app.render(r)
    assert "EGP 1,000.00" in subject and "Also spent in other currencies: USD 10.00." in text


def test_handler_sends_only_to_users_with_receipts(report):
    app, _ = report
    assert app.handler({"month": "2026-11"}, None) == {"month": "2026-11", "sent": 1, "skippedNoReceipts": 1}


def test_only_email_filter(report):
    app, _ = report
    assert app.handler({"month": "2026-11", "onlyEmail": "quiet@example.com"}, None)["sent"] == 0
