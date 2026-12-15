export type Frequency = "daily" | "weekly" | "monthly";
export type ReportFormat = "pdf" | "xlsx" | "csv";
export interface Schedule {
  id: number; name: string; source: { type: "dashboard" | "dataset"; id: number; name: string }; frequency: Frequency; time_of_day: string; weekday: number; day_of_month: number;
  timezone: string; formats: ReportFormat[]; recipients: string[]; subject: string; message: string; enabled: boolean; next_run_at: string | null; last_run_at: string | null;
  last_status: "never" | "success" | "partial" | "failed" | "retrying";
}
export interface ScheduleInput { name: string; dashboard_id?: number | null; dataset_id?: number | null; frequency: Frequency; time_of_day: string; weekday: number; day_of_month: number; timezone: string; formats: ReportFormat[]; recipients: string[]; subject: string; message: string; enabled: boolean }
export interface Delivery { id: number; trigger: string; status: "running" | "success" | "partial" | "failed"; attempt: number; results: { email: string; ok: boolean; error: string }[]; attachments: { name: string; bytes: number }[]; error: string; started_at: string; finished_at: string | null }

export const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
export const FORMAT_LABEL: Record<ReportFormat, string> = { pdf: "PDF", xlsx: "Excel", csv: "CSV" };
const ordinal = (n: number) => `${n}${[, "st", "nd", "rd"][(n % 100 >> 3) ^ 1 && n % 10] || "th"}`;

/** "Every Monday at 09:30 (Asia/Kolkata)" */
export function describeSchedule(s: Pick<Schedule, "frequency" | "time_of_day" | "weekday" | "day_of_month" | "timezone">): string {
  const when = s.frequency === "daily" ? "Every day" : s.frequency === "weekly" ? `Every ${WEEKDAYS[s.weekday] ?? "Monday"}` : `On the ${ordinal(s.day_of_month)} of every month`;
  return `${when} at ${s.time_of_day} (${s.timezone})`;
}

export function statusTone(s: string): "green" | "amber" | "red" | "slate" { return s === "success" ? "green" : s === "partial" || s === "retrying" ? "amber" : s === "failed" ? "red" : "slate"; }

export function browserZone(): string { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { return "UTC"; } }
export function timeZones(): string[] {
  try { const z = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone"); if (z?.length) return z.includes("UTC") ? z : ["UTC", ...z]; } catch { /* fall through */ }
  return ["UTC", "Europe/London", "Europe/Berlin", "America/New_York", "America/Los_Angeles", "Asia/Kolkata", "Asia/Singapore", "Asia/Tokyo", "Australia/Sydney"];
}
