import { useQuery } from "@tanstack/react-query";
import type { DashFilter, FilterControl, FilterOptions } from "../../lib/dashboards";

/** One dashboard filter control (dropdown for categories, from/to for numbers and dates). Used by the owner view and the public viewer. */
export default function FilterField({ cacheKey, load, c, value, onChange }: { cacheKey: unknown[]; load: () => Promise<FilterOptions>; c: FilterControl; value?: DashFilter; onChange: (f: DashFilter | null) => void }) {
  const opts = useQuery({ queryKey: [...cacheKey, c.dataset_id, c.column], enabled: c.dataset_id != null, staleTime: 60_000, queryFn: load });
  const label = c.label || c.column;
  const o = opts.data;
  if (!o) return <div className="text-xs text-slate-500">{label}…</div>;
  if (o.kind === "select") return (
    <div><label className="label" htmlFor={`f-${c.column}`}>{label}</label>
      <select id={`f-${c.column}`} className="input py-1.5" value={typeof value?.value === "string" ? value.value : ""} onChange={(e) => onChange(e.target.value ? { column: c.column, op: "eq", value: e.target.value } : null)}>
        <option value="">All</option>{o.values?.map((v) => <option key={v}>{v}</option>)}</select></div>);
  const [lo, hi] = Array.isArray(value?.value) ? (value.value as string[]) : ["", ""];
  const type = o.kind === "date" ? "date" : "number";
  const set = (a: string, b: string) => onChange(a || b ? { column: c.column, op: "between", value: [a || (o.min ?? ""), b || (o.max ?? "")].map((v) => String(v).slice(0, type === "date" ? 10 : 40)) } : null);
  return (
    <div><span className="label">{label}</span>
      <div className="flex items-center gap-1"><input aria-label={`${label} from`} type={type} className="input py-1.5" value={lo} onChange={(e) => set(e.target.value, hi)} /><span className="text-slate-400">–</span>
        <input aria-label={`${label} to`} type={type} className="input py-1.5" value={hi} onChange={(e) => set(lo, e.target.value)} /></div></div>);
}
