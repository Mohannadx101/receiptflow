"""Turns Textract output into a clean receipt record."""
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

WANTED = {"VENDOR_NAME", "INVOICE_RECEIPT_DATE", "TOTAL", "SUBTOTAL", "TAX"}
DATE_FORMATS = ["%m/%d/%Y", "%d/%m/%Y", "%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y", "%d.%m.%Y",
                "%m/%d/%y", "%d/%m/%y", "%b %d, %Y", "%d %b %Y"]
CURRENCIES = {"$": "USD", "€": "EUR", "£": "GBP", "EGP": "EGP", "E£": "EGP", "LE": "EGP",
              "L.E": "EGP", "ج.م": "EGP", "جنيه": "EGP"}

# Arabic-Indic and Persian digits -> ASCII, Arabic decimal/thousands separators -> . and ,
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬", "01234567890123456789.,")

# Words that mark the final total line, strongest first
TOTAL_KEYWORDS = ["الإجمالي", "الاجمالي", "إجمالي", "اجمالي", "المطلوب", "الصافي", "المجموع",
                  "grand total", "total due", "net total", "total"]
SUBTOTAL_HINTS = ["sub", "قبل", "فرعي"]
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
DATE_IN_TEXT = re.compile(r"\b(\d{1,4}[/\-.]\d{1,2}[/\-.]\d{2,4})\b")


def normalize(text):
    return (text or "").translate(DIGITS)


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
    """'$16.03' -> 16.03; '1,234.50 EGP' -> 1234.50; '١٥٠٫٧٥' -> 150.75."""
    m = NUMBER.search(normalize(text).replace(" ", ""))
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
    text = normalize(text).strip()
    if not text:
        return None
    m = DATE_IN_TEXT.search(text)
    candidates = [m.group(1)] if m else [text]
    for cand in candidates:
        for fmt in DATE_FORMATS:
            try:
                d = datetime.strptime(cand, fmt).date()
                if 2000 <= d.year <= 2100:
                    return d.isoformat()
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
                items.append({k: v for k, v in row.items() if v is not None})
    return items


def parse_expense(response):
    """Structured result from AnalyzeExpense, or None if Textract found no document."""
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
        "source": "analyze_expense",
    }


def parse_text_lines(lines):
    """Fallback for receipts AnalyzeExpense can't structure (e.g. Arabic).

    Finds the total next to a total keyword (same line, else the next line with a number),
    the first date-looking string, and uses the first line with letters as the store name.
    """
    clean = [normalize(l).strip() for l in lines if l and l.strip()]
    total = None
    for kw in TOTAL_KEYWORDS:
        for i, line in enumerate(clean):
            low = line.lower()
            if kw in low and not any(h in low for h in SUBTOTAL_HINTS):
                for cand in (line, clean[i + 1] if i + 1 < len(clean) else ""):
                    amt = parse_amount(cand)
                    if amt is not None and not DATE_IN_TEXT.search(cand):
                        total = amt
                        break
            if total is not None:
                break
        if total is not None:
            break
    date = next((d for d in (parse_date(l) for l in clean if DATE_IN_TEXT.search(l)) if d), None)
    store = next((l for l in clean if re.search(r"[A-Za-z؀-ۿ]{2,}", l)), None)
    currency = next((c for c in (detect_currency(l) for l in clean) if c), None)
    return {
        "store": store, "date_raw": None, "date": date, "total": total,
        "subtotal": None, "tax": None, "currency": currency,
        "confidence": {}, "min_confidence": Decimal("0"), "items": [],
        "source": "text_fallback",
    }


def review_reasons(data, threshold):
    """Why a parsed receipt should not be trusted automatically (empty list = trust it)."""
    reasons = []
    if data.get("total") is None:
        reasons.append("total_missing")
    if data.get("date") is None:
        reasons.append("date_missing")
    if data.get("source") == "text_fallback":
        reasons.append("fallback_ocr")
    for field, conf in (data.get("confidence") or {}).items():
        if field in ("VENDOR_NAME", "INVOICE_RECEIPT_DATE", "TOTAL") and conf < threshold:
            reasons.append(f"low_confidence_{field.lower()}")
    return reasons
