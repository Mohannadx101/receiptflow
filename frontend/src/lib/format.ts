export function money(amount: number | undefined, currency = "EGP") {
  if (amount === undefined || amount === null) return "—";
  try {
    return new Intl.NumberFormat("en-EG", { style: "currency", currency, maximumFractionDigits: 2 }).format(amount);
  } catch {
    return `${amount.toFixed(2)} ${currency}`;
  }
}

export function monthLabel(month: string) {
  const [y, m] = month.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString("en-GB", { month: "long", year: "numeric" });
}

export function shiftMonth(month: string, delta: number) {
  const [y, m] = month.split("-").map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export function thisMonth() {
  return shiftMonth(new Date().toISOString().slice(0, 7), 0);
}

export function shortDate(iso?: string) {
  if (!iso) return "No date";
  return new Date(iso + "T00:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

const REASONS: Record<string, string> = {
  low_confidence_vendor_name: "The store name was hard to read",
  low_confidence_invoice_receipt_date: "The date was hard to read",
  low_confidence_total: "The total was hard to read",
  total_missing: "No total was found",
  date_missing: "No date was found",
  fallback_ocr: "Read with the backup text scanner (common for Arabic receipts)",
  daily_limit_reached: "Today's reading limit was reached. Enter the details yourself, or upload the photo again tomorrow",
};

export function reasonText(code: string) {
  return REASONS[code] ?? code.replaceAll("_", " ");
}
