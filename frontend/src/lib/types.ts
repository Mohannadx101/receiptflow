export type Status = "PROCESSING" | "DONE" | "NEEDS_REVIEW" | "DUPLICATE" | "REJECTED" | "FAILED";

export const CATEGORIES = ["Groceries", "Food", "Transport", "Pharmacy", "Shopping", "Other"] as const;
export type Category = (typeof CATEGORIES)[number];

export interface ReceiptSummary {
  receiptId: string;
  status: Status;
  store?: string;
  date?: string;
  total?: number;
  currency?: string;
  category?: Category;
  reviewReasons?: string[];
  duplicateOf?: string;
  updatedAt?: string;
}

export interface LineItem {
  description: string;
  price?: number;
  quantity?: number;
}

export interface Receipt extends ReceiptSummary {
  subtotal?: number;
  tax?: number;
  dateRaw?: string;
  items?: LineItem[];
  confidence?: Record<string, number>;
  source?: "analyze_expense" | "text_fallback";
  imageUrl?: string;
  editedByUser?: boolean;
}

export interface MonthSummary {
  month: string;
  /** The month's main currency. Amounts are never added across currencies. */
  currency: string;
  total: number;
  byCategory: Record<Category, number>;
  receiptCount: number;
  needsReviewCount: number;
  previousMonth: string;
  previousTotal: number;
  changePercent: number | null;
  otherCurrencies: { currency: string; total: number; receiptCount: number }[];
}

export interface UploadTicket {
  receiptId: string;
  upload: { url: string; fields: Record<string, string> };
  expiresIn: number;
  maxBytes: number;
}
