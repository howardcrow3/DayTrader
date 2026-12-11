export function fmtPrice(v: number | null | undefined, unit?: string): string {
  if (v == null || Number.isNaN(v)) return "–";
  const abs = Math.abs(v);
  const d = abs >= 1000 ? 1 : abs >= 1 ? 2 : 4;
  const s = v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  return unit === "%" ? `${s}%` : s;
}

export function fmtChange(q: { change: number | null; change_pct: number | null } | null | undefined, unit?: string): string {
  if (!q || q.change == null) return "–";
  if (unit === "%") return `${q.change >= 0 ? "+" : ""}${q.change.toFixed(2)} pt`;
  if (q.change_pct == null) return "–";
  return `${q.change_pct >= 0 ? "+" : ""}${q.change_pct.toFixed(2)}%`;
}

export function dir(q: { change: number | null } | null | undefined): "up" | "down" | "flat" {
  if (!q || q.change == null || q.change === 0) return "flat";
  return q.change > 0 ? "up" : "down";
}

export function arrow(d: "up" | "down" | "flat"): string {
  return d === "up" ? "▲" : d === "down" ? "▼" : "";
}

export function ago(ts: number, now = Date.now() / 1000): string {
  const s = Math.max(0, now - ts);
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export function fmtMacro(v: number | null | undefined, unit: string, decimals: number): string {
  if (v == null) return "–";
  const s = v.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  if (unit === "k") return `${v > 0 && decimals === 0 ? "+" : ""}${s}k`.replace("+-", "-");
  if (unit === "%") return `${s}%`;
  return unit && unit !== "pt" ? `${s} ${unit}` : s;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export function fmtDate(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return `${MONTHS[m - 1]} ${d}${y !== new Date().getFullYear() ? `, ${y}` : ""}`;
}

export function etTime(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" });
}

export function compact(v: number | null | undefined): string {
  if (v == null) return "–";
  return Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(v);
}
