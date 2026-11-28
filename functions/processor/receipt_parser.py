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
# Words that mark the final total; the amount due (المطلوب) is the most reliable on Egyptian receipts
TOTAL_KEYWORDS = ["المطلوب", "الإجمالي", "الاجمالي", "إجمالي", "اجمالي", "الصافي", "المجموع",
                  "grand total", "total due", "amount due", "net total", "total"]
SUBTOTAL_HINTS = ["sub", "قبل", "فرعي"]
# Currency words that may sit next to the amount on its own line
CURRENCY_WORDS = ["جنيه مصري", "جنيه", "ج.م", "egp", "le", "l.e", "e£"]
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


def amount_only(line):
    """The amount on a line that holds nothing but a number (and maybe a currency word), else None."""
    rest = line.lower()
    for word in CURRENCY_WORDS:
        rest = rest.replace(word, " ")
    rest = re.sub(r"[\s:.,\-]", "", NUMBER.sub("", rest))
    return parse_amount(line) if not rest else None


def total_candidates(clean):
    """Amounts printed next to a total keyword.

    Arabic receipts put the amount to the LEFT of its label, so OCR (which reads left to right)
    often returns the amount on the line BEFORE the label. So we look at the label's own line,
    then the line before and the line after (those only when they hold nothing but an amount).
    """
    found = []
    for i, line in enumerate(clean):
        low = line.lower()
        if not any(kw in low for kw in TOTAL_KEYWORDS) or any(h in low for h in SUBTOTAL_HINTS):
            continue
        same = None if DATE_IN_TEXT.search(line) else parse_amount(line)
        before = amount_only(clean[i - 1]) if i > 0 else None
        after = amount_only(clean[i + 1]) if i + 1 < len(clean) else None
        for amt in (same, before, after):
            if amt is not None and amt > 0:       # a receipt total is never zero (0.00 is usually the change)
                found.append(amt)
                break
    return found


def parse_text_lines(lines):
    """Fallback for receipts AnalyzeExpense can't structure (e.g. Arabic).

    The total is the amount that appears most often next to total keywords (on Egyptian receipts the
    total, the amount due and the amount paid usually repeat it); ties go to the larger amount.
    The date is the first date-looking string, and the store is the first line with letters.
    """
    clean = [normalize(l).strip() for l in lines if l and l.strip()]
    candidates = total_candidates(clean)
    total = max(set(candidates), key=lambda a: (candidates.count(a), a)) if candidates else None
    date = next((d for d in (parse_date(l) for l in clean if DATE_IN_TEXT.search(l)) if d), None)
    store = next((l for l in clean if re.search(r"[A-Za-z\u0600-\u06FF]{2,}", l)), None)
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
