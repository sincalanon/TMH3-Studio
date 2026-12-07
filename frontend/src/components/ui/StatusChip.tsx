import { statusLabel } from "@/lib/format";

const cls: Record<string, string> = { done: "ok", running: "running", failed: "failed", cancelled: "", queued: "" };

export function StatusChip({ status }: { status: string }) {
  return <span className={`chip ${cls[status] ?? ""}`}>{statusLabel[status] ?? status}</span>;
}
