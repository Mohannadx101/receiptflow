import { useRef, useState } from "react";
import { api, uploadToS3, waitForReceipt, ApiError } from "../lib/api";
import { go } from "../lib/router";

const TYPES = ["image/jpeg", "image/png", "application/pdf"];
const MAX = 5 * 1024 * 1024;

type Phase = { kind: "idle" } | { kind: "uploading" } | { kind: "reading"; seconds: number } | { kind: "error"; message: string };

export default function Uploader({ onDone }: { onDone: () => void }) {
  const camera = useRef<HTMLInputElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [dragging, setDragging] = useState(false);

  async function handle(file: File | undefined) {
    if (!file) return;
    if (!TYPES.includes(file.type)) return setPhase({ kind: "error", message: "Use a JPG, PNG or PDF file." });
    if (file.size > MAX) return setPhase({ kind: "error", message: "That file is over 5 MB. Take a closer photo or crop it." });
    try {
      setPhase({ kind: "uploading" });
      const ticket = await api.createUpload(file.type);
      await uploadToS3(ticket, file);
      setPhase({ kind: "reading", seconds: 0 });
      const receipt = await waitForReceipt(ticket.receiptId, (s) => setPhase({ kind: "reading", seconds: s }));
      setPhase({ kind: "idle" });
      onDone();
      if (receipt) go(`/receipts/${ticket.receiptId}`);
      else setPhase({ kind: "error", message: "Still reading this one. It will appear in your list shortly." });
    } catch (e) {
      const message =
        e instanceof ApiError && e.status === 429
          ? "You've reached today's limit of 50 uploads."
          : e instanceof Error
            ? e.message
            : "Upload failed. Try again.";
      setPhase({ kind: "error", message });
    } finally {
      if (camera.current) camera.current.value = "";
      if (picker.current) picker.current.value = "";
    }
  }

  const busy = phase.kind === "uploading" || phase.kind === "reading";

  return (
    <section
      className={`uploader${dragging ? " dragging" : ""}${busy ? " busy" : ""}`}
      onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => { e.preventDefault(); setDragging(false); if (!busy) handle(e.dataTransfer.files[0]); }}
      aria-busy={busy}
    >
      {busy ? (
        <div className="uploader-progress" role="status">
          <div className="printer" aria-hidden="true"><span /></div>
          <p>{phase.kind === "uploading" ? "Uploading…" : `Reading your receipt… ${phase.seconds}s`}</p>
        </div>
      ) : (
        <>
          <div>
            <h2>Add a receipt</h2>
            <p className="muted">Photo or PDF, up to 5 MB. You can also drop a file here.</p>
          </div>
          <div className="uploader-actions">
            <button className="primary" onClick={() => camera.current?.click()}>Take photo</button>
            <button className="secondary" onClick={() => picker.current?.click()}>Choose file</button>
          </div>
          <input ref={camera} type="file" accept="image/*" capture="environment" hidden onChange={(e) => handle(e.target.files?.[0])} />
          <input ref={picker} type="file" accept={TYPES.join(",")} hidden onChange={(e) => handle(e.target.files?.[0])} />
        </>
      )}
      {phase.kind === "error" && <p className="error" role="alert">{phase.message}</p>}
    </section>
  );
}
