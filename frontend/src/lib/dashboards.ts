import type { ChartSpec } from "./types";

export type WidgetType = "kpi" | "bar" | "line" | "pie" | "table";
export type Agg = "sum" | "avg" | "count" | "min" | "max" | "nunique";
export interface WidgetConfig { metric?: { agg: Agg; column: string | null }; dimension?: string; grain?: string; limit?: number; sort?: string; drill?: string[]; columns?: string[]; sort_by?: string; sort_desc?: boolean }
export interface Widget { id: number; dataset_id: number | null; type: WidgetType; title: string; config: WidgetConfig; x: number; y: number; w: number; h: number }
export interface FilterControl { column: string; label: string; dataset_id: number | null }
export interface Dashboard { id: number; name: string; description: string; filters: FilterControl[]; updated_at: string | null; widgets: Widget[] }
export interface DashboardSummary { id: number; name: string; description: string; widgets: number; updated_at: string }
export interface DashFilter { column: string; op: "eq" | "in" | "between" | "gte" | "lte" | "contains"; value: unknown; source?: number }
export type WidgetResult =
  | { kind: "kpi"; title: string; label: string; value: number | null; rows_used: number }
  | { kind: "chart"; title: string; spec: ChartSpec; drill: { path: string[]; level: number; values: string[]; dimension: string; can_drill: boolean }; truncated: boolean; rows_used: number }
  | { kind: "table"; title: string; columns: string[]; rows: Record<string, unknown>[]; total: number; rows_used: number }
  | { kind: "error"; title: string; error: string };
export interface FilterOptions { kind: "select" | "range" | "date"; values?: string[]; min?: number | string | null; max?: number | string | null; truncated?: boolean }

export const AGGS: { value: Agg; label: string }[] = [
  { value: "sum", label: "Sum" }, { value: "avg", label: "Average" }, { value: "count", label: "Count" }, { value: "min", label: "Minimum" }, { value: "max", label: "Maximum" }, { value: "nunique", label: "Distinct count" },
];
export const WIDGET_TYPES: { value: WidgetType; label: string }[] = [{ value: "kpi", label: "KPI card" }, { value: "bar", label: "Bar chart" }, { value: "line", label: "Line chart" }, { value: "pie", label: "Pie chart" }, { value: "table", label: "Table" }];
export const DEFAULT_SIZE: Record<WidgetType, { w: number; h: number }> = { kpi: { w: 3, h: 2 }, bar: { w: 6, h: 4 }, line: { w: 6, h: 4 }, pie: { w: 4, h: 4 }, table: { w: 12, h: 5 } };

/** Add, replace or remove a filter for one column, keeping the others (the cross-filter chip behaviour). */
export function toggleFilter(filters: DashFilter[], next: DashFilter): DashFilter[] {
  const same = filters.find((f) => f.column === next.column && f.op === next.op && JSON.stringify(f.value) === JSON.stringify(next.value));
  const rest = filters.filter((f) => f.column !== next.column);
  return same ? rest : [...rest, next];
}

/** Filters in the shape the API wants, with empty control values dropped. */
export function activeFilters(filters: DashFilter[]): DashFilter[] {
  return filters.filter((f) => f.value !== "" && f.value != null && !(Array.isArray(f.value) && f.value.every((v) => v === "" || v == null)));
}

/** Drill state after clicking `label` at the current level, or after stepping back to `level`. */
export const drillInto = (values: string[], label: string) => [...values, label];
export const drillBackTo = (values: string[], level: number) => values.slice(0, Math.max(0, level));

export interface SharePerms { can_filter: boolean; can_drill: boolean; can_export_pdf: boolean }
export interface Share extends SharePerms {
  id: number; label: string; access: "public" | "private"; allowed_emails: string[]; has_password: boolean; expires_at: string | null; revoked_at: string | null;
  token_hint: string; view_count: number; last_viewed_at: string | null; created_at: string; status: "active" | "expired" | "revoked";
}
export interface CreatedShare extends Share { url: string; token: string }
export interface SharedView { status: "ok"; name: string; description: string; filters: FilterControl[]; widgets: Widget[]; permissions: SharePerms }
export interface SharedLocked { status: "locked"; requires: "login" | "password" }

/** Parse a comma/space/newline separated list of emails; returns the valid ones (lower-cased, de-duplicated) and the rejects. */
export function parseEmails(text: string): { ok: string[]; bad: string[] } {
  const ok: string[] = [], bad: string[] = [];
  for (const raw of text.split(/[\s,;]+/).map((s) => s.trim().toLowerCase()).filter(Boolean)) {
    if (/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(raw)) { if (!ok.includes(raw)) ok.push(raw); } else bad.push(raw);
  }
  return { ok, bad };
}

/** Filters a share viewer may send: nothing at all when filtering is off. */
export const viewerFilters = (perms: SharePerms, filters: DashFilter[]) => (perms.can_filter ? filters : []);
