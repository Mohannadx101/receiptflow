"""Turns a Textract AnalyzeExpense response into a clean receipt record."""
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

WANTED = {"VENDOR_NAME", "INVOICE_RECEIPT_DATE", "TOTAL", "SUBTOTAL", "TAX"}
DATE_FORMATS = ["%m/%d/%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y",
                "%m/%d/%y", "%d/%m/%y", "%b %d, %Y", "%d %b %Y"]
CURRENCIES = {"$": "USD", "€": "EUR", "£": "GBP", "EGP": "EGP", "E£": "EGP", "LE": "EGP", "ج.م": "EGP"}


def best_fields(doc):
    """For each field type keep the detection with the highest confidence."""
    best = {}
    for f in doc.get("SummaryFields", []):
        ftype = f.get("Type", {}).get("Text")
        value = f.get("ValueDetection", {})
        if ftype in WANTED and value.get("Text"):
            if ftype not in best or value.get("Confidence", 0) > best[ftype]["confidence"]:
                best[ftype] = {"text": value["Text"].strip(), "confidence": value.get("Confidence", 0)}
    return best


def parse_amount(text):
    """'$16.03' -> Decimal('16.03'); '1,234.50 EGP' -> Decimal('1234.50')."""
    if not text:
        return None
    m = re.search(r"\d[\d,]*(?:\.\d+)?", text.replace(" ", ""))
    if not m:
        return None
    try:
        return Decimal(m.group().replace(",", ""))
    except InvalidOperation:
        return None


def detect_currency(text):
    for symbol, code in CURRENCIES.items():
        if text and symbol in text:
            return code
    return None


def parse_date(text):
    """Best-effort ISO date. Returns None if no known format matches."""
    if not text:
        return None
    cleaned = text.strip().split()[0] if re.match(r"^\d", text.strip()) else text.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def line_items(doc):
    items = []
    for group in doc.get("LineItemGroups", []):
        for li in group.get("LineItems", []):
            row = {}
            for f in li.get("LineItemExpenseFields", []):
                ftype = f.get("Type", {}).get("Text")
                text = f.get("ValueDetection", {}).get("Text", "").strip()
                if ftype == "ITEM":
                    row["description"] = text
                elif ftype == "PRICE":
                    row["price"] = parse_amount(text)
                elif ftype == "QUANTITY":
                    row["quantity"] = parse_amount(text)
            if row.get("description"):
                items.append(row)
    return items


def parse_expense(response):
    docs = response.get("ExpenseDocuments", [])
    if not docs:
        return None
    doc = docs[0]
    f = best_fields(doc)
    total_text = f.get("TOTAL", {}).get("text")
    confidences = [f[k]["confidence"] for k in ("VENDOR_NAME", "INVOICE_RECEIPT_DATE", "TOTAL") if k in f]
    return {
        "store": f.get("VENDOR_NAME", {}).get("text"),
        "date_raw": f.get("INVOICE_RECEIPT_DATE", {}).get("text"),
        "date": parse_date(f.get("INVOICE_RECEIPT_DATE", {}).get("text")),
        "total": parse_amount(total_text),
        "subtotal": parse_amount(f.get("SUBTOTAL", {}).get("text")),
        "tax": parse_amount(f.get("TAX", {}).get("text")),
        "currency": detect_currency(total_text),
        "confidence": {k: Decimal(str(round(v["confidence"], 2))) for k, v in f.items()},
        "min_confidence": Decimal(str(round(min(confidences), 2))) if confidences else Decimal("0"),
        "items": line_items(doc),
    }
