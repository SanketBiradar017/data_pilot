import { useMutation, useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { AGGS, DEFAULT_SIZE, WIDGET_TYPES, type Agg, type Widget, type WidgetConfig, type WidgetType } from "../../lib/dashboards";
import type { Dataset } from "../../lib/types";
import { ErrorNote, Spinner } from "../ui";

interface Col { name: string; dtype: string }
export interface WidgetDraft { dataset_id: number; type: WidgetType; title: string; config: WidgetConfig; w?: number; h?: number }

const numeric = (c: Col) => /int|float|double|decimal/i.test(c.dtype);

export default function WidgetEditor({ datasets, initial, onClose, onSave }: { datasets: Dataset[]; initial?: Widget; onClose: () => void; onSave: (d: WidgetDraft) => Promise<unknown> }) {
  const tables = datasets.filter((d) => d.kind === "table");
  const [datasetId, setDatasetId] = useState<number>(initial?.dataset_id ?? tables[0]?.id ?? 0);
  const [type, setType] = useState<WidgetType>(initial?.type ?? "bar");
  const [title, setTitle] = useState(initial?.title ?? "");
  const [agg, setAgg] = useState<Agg>(initial?.config.metric?.agg ?? "sum");
  const [metricCol, setMetricCol] = useState<string>(initial?.config.metric?.column ?? "");
  const [dimension, setDimension] = useState(initial?.config.dimension ?? "");
  const [drill2, setDrill2] = useState(initial?.config.drill?.[1] ?? "");
  const [grain, setGrain] = useState(initial?.config.grain ?? "month");
  const [limit, setLimit] = useState(initial?.config.limit ?? 12);
  const [columns, setColumns] = useState<string[]>(initial?.config.columns ?? []);
  const [sortBy, setSortBy] = useState(initial?.config.sort_by ?? "");

  const cols = useQuery({ queryKey: ["preview-cols", datasetId], enabled: datasetId > 0, queryFn: () => api.get<{ columns: Col[] }>(`/datasets/${datasetId}/preview?limit=1&offset=0`) });
  const all = cols.data?.columns ?? [];
  const nums = all.filter(numeric);
  useEffect(() => { if (!all.length) return; if (!initial || initial.dataset_id !== datasetId) { setMetricCol(nums[0]?.name ?? ""); setDimension(all.find((c) => !numeric(c))?.name ?? all[0].name); setColumns(all.slice(0, 6).map((c) => c.name)); setDrill2(""); } }, [cols.data]); // eslint-disable-line react-hooks/exhaustive-deps

  const save = useMutation({
    mutationFn: () => {
      const metric = { agg, column: agg === "count" && !metricCol ? null : metricCol || null };
      const config: WidgetConfig = type === "table" ? { columns, ...(sortBy ? { sort_by: sortBy, sort_desc: true } : {}) }
        : type === "kpi" ? { metric }
        : { metric, dimension, limit, ...(type === "line" ? { grain } : {}), ...(drill2 && type !== "line" ? { drill: [dimension, drill2] } : {}) };
      return onSave({ dataset_id: datasetId, type, title, config, ...(initial ? {} : DEFAULT_SIZE[type]) });
    },
    onSuccess: onClose,
  });
  const needsMetricCol = agg !== "count";
  const metricCols = agg === "sum" || agg === "avg" ? nums : all;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4" role="dialog" aria-modal="true" aria-label={initial ? "Edit widget" : "Add widget"}>
      <div className="card my-8 w-full max-w-xl p-5">
        <div className="mb-4 flex items-center justify-between"><h2 className="text-lg font-semibold">{initial ? "Edit widget" : "Add widget"}</h2><button onClick={onClose} aria-label="Close" className="rounded p-1 hover:bg-slate-100 dark:hover:bg-white/10"><X className="h-5 w-5" /></button></div>
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <div className="grid gap-3 sm:grid-cols-2">
            <div><label className="label" htmlFor="we-ds">Data source</label>
              <select id="we-ds" className="input" value={datasetId} onChange={(e) => setDatasetId(Number(e.target.value))}>{tables.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></div>
            <div><label className="label" htmlFor="we-type">Widget type</label>
              <select id="we-type" className="input" value={type} onChange={(e) => setType(e.target.value as WidgetType)}>{WIDGET_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}</select></div>
          </div>
          <div><label className="label" htmlFor="we-title">Title</label><input id="we-title" className="input" maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Revenue by region" /></div>
          {type !== "table" && (
            <div className="grid gap-3 sm:grid-cols-2">
              <div><label className="label" htmlFor="we-agg">Measure</label><select id="we-agg" className="input" value={agg} onChange={(e) => setAgg(e.target.value as Agg)}>{AGGS.map((a) => <option key={a.value} value={a.value}>{a.label}</option>)}</select></div>
              {needsMetricCol && <div><label className="label" htmlFor="we-mc">Of column</label><select id="we-mc" className="input" value={metricCol} onChange={(e) => setMetricCol(e.target.value)}>{metricCols.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</select></div>}
            </div>)}
          {(type === "bar" || type === "line" || type === "pie") && (
            <div className="grid gap-3 sm:grid-cols-2">
              <div><label className="label" htmlFor="we-dim">{type === "line" ? "Over (date or category)" : "Group by"}</label><select id="we-dim" className="input" value={dimension} onChange={(e) => setDimension(e.target.value)}>{all.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</select></div>
              {type === "line" ? <div><label className="label" htmlFor="we-grain">Time step</label><select id="we-grain" className="input" value={grain} onChange={(e) => setGrain(e.target.value)}>{["day", "week", "month", "quarter", "year"].map((g) => <option key={g}>{g}</option>)}</select></div>
                : <div><label className="label" htmlFor="we-lim">Show top</label><input id="we-lim" type="number" min={1} max={50} className="input" value={limit} onChange={(e) => setLimit(Number(e.target.value))} /></div>}
              {type !== "line" && <div className="sm:col-span-2"><label className="label" htmlFor="we-drill">Drill down into (optional)</label>
                <select id="we-drill" className="input" value={drill2} onChange={(e) => setDrill2(e.target.value)}><option value="">No drill-down</option>{all.filter((c) => c.name !== dimension).map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</select>
                <p className="mt-1 text-xs text-slate-500">Click a {type === "pie" ? "slice" : "bar"} to see that group split by this column.</p></div>}
            </div>)}
          {type === "table" && (
            <div><p className="label">Columns (up to 12)</p>
              <div className="grid max-h-40 grid-cols-2 gap-1 overflow-y-auto rounded-lg border border-slate-200 p-2 dark:border-white/10">{all.map((c) => (
                <label key={c.name} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={columns.includes(c.name)} disabled={!columns.includes(c.name) && columns.length >= 12}
                  onChange={() => setColumns((cs) => (cs.includes(c.name) ? cs.filter((x) => x !== c.name) : [...cs, c.name]))} /><span className="truncate">{c.name}</span></label>))}</div>
              <div className="mt-3"><label className="label" htmlFor="we-sort">Sort by (high to low)</label><select id="we-sort" className="input" value={sortBy} onChange={(e) => setSortBy(e.target.value)}><option value="">Original order</option>{all.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</select></div>
            </div>)}
          <ErrorNote error={save.error ?? cols.error} />
          <div className="flex justify-end gap-2 pt-2"><button type="button" className="btn-ghost" onClick={onClose}>Cancel</button>
            <button className="btn-primary" disabled={save.isPending || !datasetId || cols.isLoading || (type === "table" && !columns.length)}>{save.isPending && <Spinner />} {initial ? "Save widget" : "Add widget"}</button></div>
        </form>
      </div>
    </div>
  );
}
