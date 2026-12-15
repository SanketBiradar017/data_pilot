export type Interval = "off" | "15m" | "1h" | "1d" | "1w" | "1M";

export const INTERVALS: { value: Interval; label: string }[] = [
  { value: "off", label: "Manual only" }, { value: "15m", label: "Every 15 minutes" }, { value: "1h", label: "Hourly" },
  { value: "1d", label: "Daily" }, { value: "1w", label: "Weekly" }, { value: "1M", label: "Monthly" },
];

export interface GoogleConnection { id: number; provider: string; email: string; status: "active" | "revoked" | "error"; connected_at: string }
export interface GoogleStatus { configured: boolean; redirect_uri: string; connections: GoogleConnection[] }
export interface SheetFile { id: string; name: string; modified: string | null; owner: string }
export interface Worksheet { id: number; title: string; rows: number | null; columns: number | null }
export interface SourceInfo {
  provider?: string; label?: string; dataset_id: number; connection_id: number | null; spreadsheet_id: string; spreadsheet_name: string; worksheet: string; interval: Interval;
  notify_on_failure: boolean; next_run_at: string | null; last_run_at: string | null; last_status: "never" | "success" | "unchanged" | "retrying" | "failed";
  last_error: string; consecutive_failures: number;
}
export interface RefreshRun { id: number; trigger: string; status: "running" | "success" | "unchanged" | "failed"; attempt: number; rows: number | null; rows_before: number | null; error: string; started_at: string; finished_at: string | null }
export interface AppNotification { id: number; kind: string; title: string; body: string; link: string; created_at: string; read: boolean }

/** Message for the `?google=` result the OAuth callback redirects back with. */
export function googleResultMessage(code: string | null): { tone: "ok" | "error"; text: string } | null {
  switch (code) {
    case null: case "": return null;
    case "connected": return { tone: "ok", text: "Google account connected." };
    case "denied": return { tone: "error", text: "Google access was not granted, so nothing was connected." };
    case "invalid_state": return { tone: "error", text: "That sign-in link expired or was not started here. Please try connecting again." };
    default: return { tone: "error", text: "Google could not complete the connection. Please try again." };
  }
}

export function intervalLabel(i: Interval): string { return INTERVALS.find((x) => x.value === i)?.label ?? i; }

export function statusTone(s: string): "green" | "amber" | "red" | "slate" {
  return s === "success" ? "green" : s === "retrying" ? "amber" : s === "failed" ? "red" : "slate";
}
