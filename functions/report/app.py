"""Monthly report Lambda: runs on the 1st of each month (EventBridge Scheduler).

For every confirmed user with receipts last month, it emails a summary through SES:
total spent, totals by category, change vs the month before, and receipts still to review.

Manual run for testing:  {"month": "2025-11"}  and optionally  {"onlyEmail": "you@example.com"}
"""
import html
import json
import logging
import os
from datetime import date
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key

log = logging.getLogger()
log.setLevel(logging.INFO)

table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
cognito = boto3.client("cognito-idp")
ses = boto3.client("sesv2")

USER_POOL_ID = os.environ["USER_POOL_ID"]
SENDER = os.environ["SENDER_EMAIL"]
WEBSITE = os.environ.get("WEBSITE_URL", "")
CATEGORIES = ["Groceries", "Food", "Transport", "Pharmacy", "Shopping", "Other"]


def handler(event, context):
    event = event or {}
    month = event.get("month") or previous_month(date.today())
    only = (event.get("onlyEmail") or "").lower()
    sent = skipped = 0
    for user in confirmed_users():
        if only and user["email"].lower() != only:
            continue
        report = build_report(user["sub"], month)
        if report["receiptCount"] == 0:
            skipped += 1
            continue
        try:
            send(user["email"], report)
            sent += 1
        except Exception:
            log.exception("Could not email %s", user["sub"])   # one bad address shouldn't stop the rest
    result = {"month": month, "sent": sent, "skippedNoReceipts": skipped}
    log.info(json.dumps({"event": "monthly_report", **result}))
    return result


def previous_month(today):
    return f"{today.year - 1}-12" if today.month == 1 else f"{today.year}-{today.month - 1:02d}"


def confirmed_users():
    paginator = cognito.get_paginator("list_users")
    for page in paginator.paginate(UserPoolId=USER_POOL_ID):
        for u in page["Users"]:
            attrs = {a["Name"]: a["Value"] for a in u.get("Attributes", [])}
            if u.get("Enabled", True) and u.get("UserStatus") == "CONFIRMED" and attrs.get("email"):
                yield {"sub": attrs["sub"], "email": attrs["email"]}


def month_totals(user_id, month):
    items, start = [], None
    while True:
        kwargs = {"IndexName": "GSI1",
                  "KeyConditionExpression": Key("GSI1PK").eq(f"USER#{user_id}") & Key("GSI1SK").begins_with(month)}
        if start:
            kwargs["ExclusiveStartKey"] = start
        page = table.query(**kwargs)
        items += page.get("Items", [])
        start = page.get("LastEvaluatedKey")
        if not start:
            break
    by_cat = {c: Decimal("0") for c in CATEGORIES}
    count = review = 0
    currencies = {}
    for i in items:
        if i.get("status") not in ("DONE", "NEEDS_REVIEW") or i.get("total") is None:
            continue
        cat = i.get("category") if i.get("category") in by_cat else "Other"
        by_cat[cat] += i["total"]
        count += 1
        review += i["status"] == "NEEDS_REVIEW"
        currencies[i.get("currency") or "EGP"] = currencies.get(i.get("currency") or "EGP", 0) + 1
    currency = max(currencies, key=currencies.get) if currencies else "EGP"
    return {"total": sum(by_cat.values()), "byCategory": by_cat, "receiptCount": count,
            "needsReviewCount": review, "currency": currency}


def build_report(user_id, month):
    this = month_totals(user_id, month)
    y, m = map(int, month.split("-"))
    before = previous_month(date(y, m, 1))
    last = month_totals(user_id, before)
    change = None
    if last["total"]:
        change = round(float((this["total"] - last["total"]) / last["total"] * 100), 1)
    return {"month": month, **this, "previousMonth": before, "previousTotal": last["total"], "changePercent": change}


def month_name(month):
    y, m = map(int, month.split("-"))
    return date(y, m, 1).strftime("%B %Y")


def fmt(amount, currency):
    return f"{currency} {amount:,.2f}"


def render(report):
    cur, name = report["currency"], month_name(report["month"])
    rows = [(c, v) for c, v in sorted(report["byCategory"].items(), key=lambda kv: -kv[1]) if v > 0]
    if report["changePercent"] is None:
        change = "No receipts the month before to compare with."
    else:
        word = "more" if report["changePercent"] > 0 else "less"
        change = f"{abs(report['changePercent'])}% {word} than {month_name(report['previousMonth'])}."
    review = report["needsReviewCount"]
    review_line = (f"{review} receipt{'s' if review != 1 else ''} still need{'s' if review == 1 else ''} a quick check."
                   if review else "Every receipt has been checked.")

    text = "\n".join([
        f"Your spending for {name}",
        f"Total: {fmt(report['total'], cur)} across {report['receiptCount']} receipts",
        change, "",
        *[f"  {c}: {fmt(v, cur)}" for c, v in rows], "",
        review_line,
        f"Open ReceiptFlow: {WEBSITE}" if WEBSITE else "",
    ])

    cat_rows = "".join(
        f'<tr><td style="padding:6px 0">{html.escape(c)}</td>'
        f'<td style="padding:6px 0;text-align:right">{fmt(v, cur)}</td></tr>' for c, v in rows)
    button = (f'<p style="margin-top:24px"><a href="{html.escape(WEBSITE)}" style="background:#2b4eff;color:#fff;'
              f'padding:10px 18px;border-radius:6px;text-decoration:none">Open ReceiptFlow</a></p>') if WEBSITE else ""
    body = f"""<div style="background:#e6ebf0;padding:24px;font-family:Arial,sans-serif;color:#17202a">
  <div style="max-width:460px;margin:0 auto;background:#fff;padding:24px">
    <h1 style="font-size:20px;margin:0 0 4px">Your spending for {html.escape(name)}</h1>
    <p style="color:#5a6774;margin:0 0 16px">{report['receiptCount']} receipts</p>
    <p style="font-family:Courier,monospace;font-size:26px;font-weight:bold;margin:0">{fmt(report['total'], cur)}</p>
    <p style="color:#5a6774;margin:4px 0 16px">{html.escape(change)}</p>
    <table style="width:100%;border-top:2px dashed #d2dae1;font-family:Courier,monospace;font-size:14px">{cat_rows}</table>
    <p style="margin-top:16px">{html.escape(review_line)}</p>
    {button}
  </div>
</div>"""
    return f"ReceiptFlow: {fmt(report['total'], cur)} spent in {name}", text, body


def send(to, report):
    subject, text, body = render(report)
    ses.send_email(
        FromEmailAddress=f"ReceiptFlow <{SENDER}>",
        Destination={"ToAddresses": [to]},
        Content={"Simple": {"Subject": {"Data": subject},
                            "Body": {"Text": {"Data": text}, "Html": {"Data": body}}}},
    )
