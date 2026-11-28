import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions" / "processor"))
from receipt_parser import parse_amount, parse_date, parse_expense  # noqa: E402


def field(t, text, conf):
    return {"Type": {"Text": t}, "ValueDetection": {"Text": text, "Confidence": conf}}


SAMPLE = {"ExpenseDocuments": [{
    "SummaryFields": [
        field("NAME", "M", 71.9), field("VENDOR_NAME", "M", 71.90152740478516),
        field("INVOICE_RECEIPT_DATE", "11/24/2025", 99.99797058105469),
        field("SUBTOTAL", "$14.77", 99.99), field("TAX", "$1.26", 99.98),
        field("TOTAL", "$16.03", 99.99949645996094), field("OTHER", "APPROVED", 99.9),
    ],
    "LineItemGroups": [{"LineItems": [{"LineItemExpenseFields": [
        field("ITEM", "Big Burger", 99.0), field("PRICE", "$9.99", 99.0), field("QUANTITY", "1", 98.0)]}]}],
}]}


def test_parses_sample_receipt():
    r = parse_expense(SAMPLE)
    assert r["store"] == "M"
    assert r["date"] == "2025-11-24"
    assert r["total"] == Decimal("16.03")
    assert r["tax"] == Decimal("1.26")
    assert r["currency"] == "USD"
    assert r["min_confidence"] == Decimal("71.9")
    assert r["items"] == [{"description": "Big Burger", "price": Decimal("9.99"), "quantity": Decimal("1")}]


def test_amounts():
    assert parse_amount("1,234.50 EGP") == Decimal("1234.50")
    assert parse_amount("no number") is None


def test_dates():
    assert parse_date("24/11/2025") == "2025-11-24"
    assert parse_date("2025-11-24") == "2025-11-24"
    assert parse_date("garbage") is None


def test_empty_response():
    assert parse_expense({"ExpenseDocuments": []}) is None
