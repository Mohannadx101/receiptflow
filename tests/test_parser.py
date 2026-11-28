from decimal import Decimal

from categories import categorize
from receipt_parser import (parse_amount, parse_date, parse_expense,  # noqa: E402
                            parse_text_lines, review_reasons)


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
    assert (r["store"], r["date"], r["total"], r["tax"], r["currency"]) == \
        ("M", "2025-11-24", Decimal("16.03"), Decimal("1.26"), "USD")
    assert r["min_confidence"] == Decimal("71.9")
    assert r["items"] == [{"description": "Big Burger", "price": Decimal("9.99"), "quantity": Decimal("1")}]


def test_sample_receipt_needs_review_for_store_name():
    assert review_reasons(parse_expense(SAMPLE), Decimal("85")) == ["low_confidence_vendor_name"]


def test_confident_receipt_is_trusted():
    r = parse_expense(SAMPLE)
    r["confidence"]["VENDOR_NAME"] = Decimal("98")
    assert review_reasons(r, Decimal("85")) == []


def test_amounts():
    assert parse_amount("1,234.50 EGP") == Decimal("1234.50")
    assert parse_amount("١٥٠٫٧٥ ج.م") == Decimal("150.75")
    assert parse_amount("no number") is None


def test_dates():
    assert parse_date("24/11/2025") == "2025-11-24"
    assert parse_date("2025-11-24 14:32") == "2025-11-24"
    assert parse_date("التاريخ: ٢٤/١١/٢٠٢٥") == "2025-11-24"
    assert parse_date("garbage") is None


def test_empty_response():
    assert parse_expense({"ExpenseDocuments": []}) is None


def test_arabic_fallback_total_on_same_line():
    lines = ["سوبر ماركت المدينة", "التاريخ ٢٤/١١/٢٠٢٥", "خبز 2 15.00", "لبن 1 45.50",
             "المجموع الفرعي 60.50", "ضريبة 8.47", "الإجمالي 68.97 ج.م", "شكرا لزيارتكم"]
    r = parse_text_lines(lines)
    assert (r["store"], r["date"], r["total"], r["currency"]) == \
        ("سوبر ماركت المدينة", "2025-11-24", Decimal("68.97"), "EGP")
    assert "fallback_ocr" in review_reasons(r, Decimal("85"))


def test_fallback_total_on_next_line():
    lines = ["PHARMACY X", "12/10/2025", "Total", "EGP 250.00"]
    assert parse_text_lines(lines)["total"] == Decimal("250.00")


def test_fallback_no_total():
    r = parse_text_lines(["random text", "nothing here"])
    assert r["total"] is None
    assert "total_missing" in review_reasons(r, Decimal("85"))


def test_categories():
    assert categorize("CARREFOUR CITY STARS") == "Groceries"
    assert categorize("صيدلية العزبي") == "Pharmacy"
    assert categorize("Starbucks") == "Food"
    assert categorize("Uber BV") == "Transport"
    assert categorize("M") == "Other"
    assert categorize(None) == "Other"


# Lines in the order Textract returns them for a real Egyptian supermarket receipt layout:
# amounts sit to the LEFT of their Arabic labels, so each amount comes before its label.
EGYPT_RECEIPT = ["اسواق القصر", "0127001666 - 035304111", "بيان اسعار", "PM 02:02 2026/11/17", "التاريخ /",
                 "52913", "رقم", "الإجمالي السعر الكمية اسم الصنف الكود", "15.00 15.00 1 بيبسي بلاستيك 390 مللي 622300136",
                 "47.50 380.0 0.12 تركي فديم 10011", "11.00 11.00 1 كوفي بريك موكا 622300027",
                 "13.13", "عدد القطع:", "Cash", "طريقة الدفع:", "94.50", "الاجمالي:", "0", "خدمة توصيل:",
                 "94.50 جنيه مصري", "المطلوب", "94.50", "المدفوع:", "0.00", "الباقي:"]


def test_egyptian_receipt_amount_before_label():
    r = parse_text_lines(EGYPT_RECEIPT)
    assert r["total"] == Decimal("94.50")            # not 0 (delivery), not 0.00 (change), not 13.13 (item count)
    assert r["store"] == "اسواق القصر" and r["date"] == "2026-11-17" and r["currency"] == "EGP"


def test_zero_is_never_a_total():
    assert parse_text_lines(["Shop", "Total", "0.00"])["total"] is None


def test_neighbour_line_with_other_words_is_ignored():
    # the line after "Total" is another label with a number, not the total
    assert parse_text_lines(["Shop", "Total 120.00", "Cash 200.00", "Change 80.00"])["total"] == Decimal("120.00")
