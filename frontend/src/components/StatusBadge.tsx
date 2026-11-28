import type { Status } from "../lib/types";

const LABELS: Record<Status, string> = {
  PROCESSING: "Reading…",
  DONE: "Checked",
  NEEDS_REVIEW: "Needs review",
  DUPLICATE: "Duplicate",
  REJECTED: "Rejected",
  FAILED: "Couldn't read",
};

export default function StatusBadge({ status }: { status: Status }) {
  return <span className={`badge badge-${status.toLowerCase()}`}>{LABELS[status] ?? status}</span>;
}
