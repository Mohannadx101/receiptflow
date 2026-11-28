import { useCallback, useEffect, useState } from "react";
import { api, SignedOut } from "../lib/api";
import { money, monthLabel, shiftMonth, shortDate, thisMonth } from "../lib/format";
import { CATEGORIES, type MonthSummary, type ReceiptSummary } from "../lib/types";
import StatusBadge from "./StatusBadge";
import Uploader from "./Uploader";

type Filter = "all" | "review";

export default function Dashboard({ onSignedOut }: { onSignedOut: () => void }) {
  const [month, setMonth] = useState(thisMonth());
  const [summary, setSummary] = useState<MonthSummary | null>(null);
  const [receipts, setReceipts] = useState<ReceiptSummary[] | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [s, all] = await Promise.all([api.summary(month), api.listReceipts()]);
      setSummary(s);
      setReceipts(all.receipts);
    } catch (e) {
      if (e instanceof SignedOut) return onSignedOut();
      setError(e instanceof Error ? e.message : "Couldn't load your receipts.");
    }
  }, [month, onSignedOut]);

  useEffect(() => { load(); }, [load]);

  const inMonth = (receipts ?? []).filter((r) => r.date?.startsWith(month));
  const undated = (receipts ?? []).filter((r) => !r.date && r.updatedAt?.startsWith(month));
  const toReview = (receipts ?? []).filter((r) => r.status === "NEEDS_REVIEW");
  const shown = filter === "review" ? toReview : [...inMonth, ...undated];
  const currency = summary?.currency ?? "EGP";
  const biggest = summary ? Math.max(...CATEGORIES.map((c) => summary.byCategory[c] ?? 0), 0) : 0;

  return (
    <div className="dashboard">
      <section className="month">
        <div className="month-nav">
          <button className="icon-button" onClick={() => setMonth(shiftMonth(month, -1))} aria-label="Previous month">‹</button>
          <h1>{monthLabel(month)}</h1>
          <button className="icon-button" onClick={() => setMonth(shiftMonth(month, 1))} aria-label="Next month" disabled={month >= thisMonth()}>›</button>
        </div>

        <div className="slip month-slip">
          <div className="slip-row"><span>Receipts</span><span>{summary?.receiptCount ?? "–"}</span></div>
          <div className="slip-row"><span>Last month</span><span>{summary ? money(summary.previousTotal, currency) : "–"}</span></div>
          <div className="slip-rule" />
          <div className="slip-total">
            <span>Total spent</span>
            <strong>{summary ? money(summary.total, currency) : "–"}</strong>
          </div>
          {(summary?.otherCurrencies ?? []).map((o) => (
            <div className="slip-row slip-other" key={o.currency}>
              <span>Also in {o.currency}</span>
              <span>{money(o.total, o.currency)}</span>
            </div>
          ))}
          {summary?.changePercent !== null && summary?.changePercent !== undefined && (
            <p className={`change ${summary.changePercent > 0 ? "up" : "down"}`}>
              {summary.changePercent > 0 ? "▲" : "▼"} {Math.abs(summary.changePercent)}% vs {monthLabel(summary.previousMonth)}
            </p>
          )}
        </div>

        <div className="categories" aria-label="Spending by category">
          {CATEGORIES.map((c) => {
            const value = summary?.byCategory[c] ?? 0;
            return (
              <div className="cat" key={c}>
                <span className="cat-name">{c}</span>
                <span className="cat-bar"><span className={`cat-fill cat-${c.toLowerCase()}`} style={{ width: biggest ? `${(value / biggest) * 100}%` : 0 }} /></span>
                <span className="cat-value">{value ? money(value, currency) : "—"}</span>
              </div>
            );
          })}
        </div>
      </section>

      <section className="receipts">
        <Uploader onDone={load} />

        <div className="list-head">
          <div className="tabs" role="tablist">
            <button role="tab" aria-selected={filter === "all"} className={filter === "all" ? "tab on" : "tab"} onClick={() => setFilter("all")}>
              This month
            </button>
            <button role="tab" aria-selected={filter === "review"} className={filter === "review" ? "tab on" : "tab"} onClick={() => setFilter("review")}>
              Needs review{toReview.length ? ` (${toReview.length})` : ""}
            </button>
          </div>
          <button className="link-button" onClick={load}>Refresh</button>
        </div>

        {error && <p className="error" role="alert">{error}</p>}
        {receipts === null && !error && <p className="muted">Loading your receipts…</p>}
        {receipts !== null && shown.length === 0 && (
          <p className="empty">
            {filter === "review" ? "Nothing to check. Every receipt has been confirmed." : `No receipts for ${monthLabel(month)} yet. Add one above.`}
          </p>
        )}

        <ul className="receipt-list">
          {shown.map((r) => (
            <li key={r.receiptId}>
              <a href={`#/receipts/${r.receiptId}`} className="receipt-row">
                <span className="row-main">
                  <span className="row-store">{r.store ?? (r.status === "DUPLICATE" ? "Already uploaded" : r.status === "REJECTED" || r.status === "FAILED" ? "Unreadable file" : "Unknown store")}</span>
                  <span className="row-meta muted">{shortDate(r.date)}{r.category ? `, ${r.category}` : ""}</span>
                </span>
                <StatusBadge status={r.status} />
                <span className="row-total">{money(r.total, r.currency)}</span>
              </a>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
