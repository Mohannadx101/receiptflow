import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError, SignedOut } from "../lib/api";
import { money, reasonText, shortDate } from "../lib/format";
import { CATEGORIES, type Category, type Receipt } from "../lib/types";
import StatusBadge from "./StatusBadge";

export default function ReceiptView({ id, onSignedOut }: { id: string; onSignedOut: () => void }) {
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);

  useEffect(() => {
    setReceipt(null);
    api.getReceipt(id).then(setReceipt).catch((e) => {
      if (e instanceof SignedOut) return onSignedOut();
      setError(e instanceof ApiError && e.status === 404 ? "This receipt doesn't exist." : e.message);
    });
  }, [id, onSignedOut]);

  if (error) return <div className="detail"><a href="#/" className="back">Back to receipts</a><p className="error">{error}</p></div>;
  if (!receipt) return <div className="detail"><p className="muted">Loading…</p></div>;

  const editable = receipt.status === "DONE" || receipt.status === "NEEDS_REVIEW";

  return (
    <div className="detail">
      <a href="#/" className="back">Back to receipts</a>

      <div className="detail-grid">
        <figure className="photo">
          {receipt.imageUrl && receipt.status !== "REJECTED" ? (
            receipt.imageUrl.includes(".pdf?") ? (
              <a href={receipt.imageUrl} target="_blank" rel="noreferrer">Open the PDF</a>
            ) : (
              <img src={receipt.imageUrl} alt={`Receipt from ${receipt.store ?? "unknown store"}`} />
            )
          ) : (
            <p className="muted">No preview for this file.</p>
          )}
        </figure>

        <div className="detail-side">
          <div className="detail-head">
            <StatusBadge status={receipt.status} />
            {receipt.editedByUser && <span className="muted">Checked by you</span>}
          </div>

          {receipt.status === "NEEDS_REVIEW" && (
            <div className="review-box">
              <p><strong>Check these before trusting the numbers:</strong></p>
              <ul>{(receipt.reviewReasons ?? []).map((r) => <li key={r}>{reasonText(r)}</li>)}</ul>
              {!editing && <button className="primary" onClick={() => setEditing(true)}>Review and fix</button>}
            </div>
          )}
          {receipt.status === "DUPLICATE" && (
            <p className="review-box">
              You already uploaded this exact photo. It isn't counted twice.{" "}
              {receipt.duplicateOf && <a href={`#/receipts/${receipt.duplicateOf}`}>Open the original</a>}
            </p>
          )}
          {receipt.status === "FAILED" && (
            <p className="review-box">
              We tried three times and couldn't read this file. It may be damaged. Take a new photo and upload it again.
            </p>
          )}
          {receipt.status === "REJECTED" && (
            <p className="review-box">This file isn't a readable JPG, PNG or PDF, so it wasn't processed.</p>
          )}

          {editing ? (
            <EditForm receipt={receipt} onCancel={() => setEditing(false)} onSaved={(r) => { setReceipt(r); setEditing(false); }} />
          ) : (
            editable && <Slip receipt={receipt} onEdit={() => setEditing(true)} />
          )}
        </div>
      </div>
    </div>
  );
}

function Slip({ receipt, onEdit }: { receipt: Receipt; onEdit: () => void }) {
  const cur = receipt.currency ?? "EGP";
  return (
    <div className="slip receipt-slip">
      <h2 className="slip-store">{receipt.store ?? "Unknown store"}</h2>
      <p className="slip-sub">{shortDate(receipt.date)} | {receipt.category ?? "Other"}</p>
      <div className="slip-rule" />
      {(receipt.items ?? []).map((item, i) => (
        <div className="slip-row" key={i}>
          <span>{item.quantity && item.quantity !== 1 ? `${item.quantity} x ` : ""}{item.description}</span>
          <span>{item.price !== undefined ? money(item.price, cur) : ""}</span>
        </div>
      ))}
      {(receipt.items ?? []).length > 0 && <div className="slip-rule" />}
      {receipt.subtotal !== undefined && <div className="slip-row"><span>Subtotal</span><span>{money(receipt.subtotal, cur)}</span></div>}
      {receipt.tax !== undefined && <div className="slip-row"><span>Tax</span><span>{money(receipt.tax, cur)}</span></div>}
      <div className="slip-total"><span>Total</span><strong>{money(receipt.total, cur)}</strong></div>
      <button className="secondary slip-edit" onClick={onEdit}>Edit details</button>
    </div>
  );
}

function EditForm({ receipt, onCancel, onSaved }: { receipt: Receipt; onCancel: () => void; onSaved: (r: Receipt) => void }) {
  const [store, setStore] = useState(receipt.store ?? "");
  const [date, setDate] = useState(receipt.date ?? "");
  const [total, setTotal] = useState(receipt.total?.toString() ?? "");
  const [currency, setCurrency] = useState(receipt.currency ?? "EGP");
  const [category, setCategory] = useState<Category>(receipt.category ?? "Other");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const updated = await api.updateReceipt(receipt.receiptId, {
        store: store.trim(), category, currency,
        ...(date ? { date } : {}),
        ...(total ? { total: Number(total) } : {}),
      });
      onSaved({ ...receipt, ...updated, reviewReasons: [], editedByUser: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't save. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="slip edit-form" onSubmit={save}>
      <label>Store<input required maxLength={100} value={store} onChange={(e) => setStore(e.target.value)} /></label>
      <div className="two">
        <label>Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
        <label>Category
          <select value={category} onChange={(e) => setCategory(e.target.value as Category)}>
            {CATEGORIES.map((c) => <option key={c}>{c}</option>)}
          </select>
        </label>
      </div>
      <div className="two">
        <label>Total<input inputMode="decimal" value={total} onChange={(e) => setTotal(e.target.value)} pattern="\d+(\.\d{1,2})?" /></label>
        <label>Currency<input maxLength={3} value={currency} onChange={(e) => setCurrency(e.target.value.toUpperCase())} /></label>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="form-actions">
        <button className="primary" disabled={busy}>{busy ? "Saving…" : "Save changes"}</button>
        <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
