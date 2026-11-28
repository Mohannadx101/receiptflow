import { config } from "./config";
import { idToken } from "./auth";
import type { MonthSummary, Receipt, ReceiptSummary, UploadTicket } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export class SignedOut extends Error {}

async function call<T>(method: string, path: string, body?: unknown, retry = true): Promise<T> {
  const token = await idToken(!retry);
  if (!token) throw new SignedOut();
  const res = await fetch(config().apiUrl + path, {
    method,
    headers: { Authorization: token, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401 && retry) return call<T>(method, path, body, false); // token just expired: refresh once
  if (res.status === 401) throw new SignedOut();
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data.error ?? data.message ?? `Request failed (${res.status})`);
  return data as T;
}

export const api = {
  listReceipts: (month?: string) =>
    call<{ receipts: ReceiptSummary[]; count: number }>("GET", `/receipts${month ? `?month=${month}` : ""}`),
  getReceipt: (id: string) => call<Receipt>("GET", `/receipts/${encodeURIComponent(id)}`),
  updateReceipt: (id: string, changes: Partial<Pick<Receipt, "store" | "date" | "total" | "currency" | "category">>) =>
    call<ReceiptSummary>("PATCH", `/receipts/${encodeURIComponent(id)}`, changes),
  summary: (month: string) => call<MonthSummary>("GET", `/summary?month=${month}`),
  createUpload: (contentType: string) => call<UploadTicket>("POST", "/uploads", { contentType }),
};

/** Sends the file straight to S3 with the presigned form. The API never sees the image bytes. */
export async function uploadToS3(ticket: UploadTicket, file: File) {
  const form = new FormData();
  Object.entries(ticket.upload.fields).forEach(([k, v]) => form.append(k, v));
  form.append("file", file);
  const res = await fetch(ticket.upload.url, { method: "POST", body: form });
  if (!res.ok) throw new ApiError(res.status, "The upload didn't go through. Try again.");
}

/** Waits until the pipeline has finished with a receipt (or gives up after ~60 s). */
export async function waitForReceipt(id: string, onTick?: (seconds: number) => void): Promise<Receipt | null> {
  const started = Date.now();
  while (Date.now() - started < 60_000) {
    await new Promise((r) => setTimeout(r, 2000));
    onTick?.(Math.round((Date.now() - started) / 1000));
    try {
      const r = await api.getReceipt(id);
      if (r.status !== "PROCESSING") return r;
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) throw e; // 404 = not picked up yet
    }
  }
  return null;
}
