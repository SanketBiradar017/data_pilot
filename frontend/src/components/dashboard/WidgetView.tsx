import { ChevronRight, Pencil, Trash2 } from "lucide-react";
import { formatNumber, useNumFmt } from "../../lib/numfmt";
import { drillBackTo, type Widget, type WidgetResult } from "../../lib/dashboards";
import { ChartRenderer } from "../ChartRenderer";
import { Spinner } from "../ui";

function Cell({ v }: { v: unknown }) {
  const { mode } = useNumFmt();
  if (v == null) return <span className="text-slate-400">—</span>;
  return <>{typeof v === "number" ? formatNumber(v, mode) : String(v)}</>;
}

/** Renders one widget's result. `onPick` fires when a chart category is clicked (drill-down or cross-filter, decided by the parent). */
export function WidgetBody({ result, loading, onPick, onDrillBack }: { result?: WidgetResult; loading: boolean; onPick?: (label: string) => void; onDrillBack?: (values: string[]) => void }) {
  const { mode } = useNumFmt();
  if (!result) return <div className="flex h-full items-center justify-center">{loading ? <Spinner className="h-5 w-5 text-brand-600" /> : null}</div>;
  if (result.kind === "error") return <p role="alert" className="p-3 text-sm text-red-700 dark:text-red-300">{result.error}</p>;
  if (result.kind === "kpi") return (
    <div className="flex h-full flex-col justify-center">
      <p className="font-display text-4xl font-bold lining-nums tabular-nums">{result.value == null ? "n/a" : formatNumber(result.value, mode)}</p>
      <p className="mt-1 text-sm text-slate-500">{result.label}</p>
    </div>);
  if (result.kind === "table") return (
    <div className="h-full overflow-auto"><table className="min-w-full text-sm"><thead><tr>{result.columns.map((c) => <th key={c} className="th sticky top-0">{c}</th>)}</tr></thead>
      <tbody>{result.rows.map((r, i) => <tr key={i}>{result.columns.map((c) => <td key={c} className="td whitespace-nowrap"><Cell v={r[c]} /></td>)}</tr>)}</tbody></table>
      {result.total > result.rows.length && <p className="px-3 py-2 text-xs text-slate-500">Showing {result.rows.length} of {result.total.toLocaleString()} rows</p>}</div>);
  const d = result.drill;
  return (
    <div className="flex h-full min-h-0 flex-col">
      {d.path.length > 1 && (
        <nav aria-label="Drill path" className="mb-1 flex flex-wrap items-center gap-1 text-xs text-slate-500">
          <button className={d.level === 0 ? "font-semibold text-slate-800 dark:text-slate-100" : "underline"} disabled={d.level === 0} onClick={() => onDrillBack?.(drillBackTo(d.values, 0))}>{d.path[0]}</button>
          {d.values.map((v, i) => (<span key={i} className="flex items-center gap-1"><ChevronRight className="h-3 w-3" />
            <button className={i + 1 === d.level ? "font-semibold text-slate-800 dark:text-slate-100" : "underline"} disabled={i + 1 === d.level} onClick={() => onDrillBack?.(drillBackTo(d.values, i + 1))}>{v}</button></span>))}
          {d.can_drill && <span className="ml-1 italic">click to drill into {d.path[d.level + 1]}</span>}
        </nav>)}
      <div className="min-h-0 flex-1"><ChartRenderer spec={result.spec} height="100%" bare onSelect={onPick} /></div>
      {result.truncated && <p className="text-[11px] text-slate-500">Top {result.spec.data.length} shown</p>}
    </div>);
}

export function WidgetFrame({ widget, editing, children, onEdit, onDelete, dragProps, onResizeDown }: {
  widget: Widget; editing: boolean; children: React.ReactNode; onEdit: () => void; onDelete: () => void; dragProps: React.HTMLAttributes<HTMLElement>; onResizeDown: (e: React.PointerEvent) => void;
}) {
  return (
    <section className={`card flex h-full min-w-0 flex-col overflow-hidden ${editing ? "ring-1 ring-brand-500/50" : ""}`} aria-label={widget.title || widget.type}>
      <header {...dragProps} className={`flex items-center justify-between gap-2 border-b border-slate-100 px-3 py-2 dark:border-white/5 ${editing ? "cursor-grab touch-none select-none active:cursor-grabbing" : ""}`}>
        <h3 className="min-w-0 truncate text-sm font-semibold">{widget.title || "Untitled"}</h3>
        {editing && <span className="flex shrink-0 gap-1" onPointerDown={(e) => e.stopPropagation()}>
          <button className="rounded p-1 text-slate-400 hover:text-brand-600" aria-label={`Edit ${widget.title || "widget"}`} onClick={onEdit}><Pencil className="h-4 w-4" /></button>
          <button className="rounded p-1 text-slate-400 hover:text-red-600" aria-label={`Remove ${widget.title || "widget"}`} onClick={onDelete}><Trash2 className="h-4 w-4" /></button></span>}
      </header>
      <div className="min-h-0 flex-1 p-3">{children}</div>
      {editing && <div role="presentation" onPointerDown={onResizeDown} className="absolute bottom-0 right-0 h-5 w-5 cursor-nwse-resize touch-none" aria-hidden="true"><span className="absolute bottom-1 right-1 h-2.5 w-2.5 border-b-2 border-r-2 border-brand-600" /></div>}
    </section>
  );
}
