import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Download, Filter as FilterIcon, LayoutGrid, Pencil, Plus, Save, Share2, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { useDatasets } from "../components/DatasetPicker";
import FilterField from "../components/dashboard/FilterField";
import ShareDialog from "../components/dashboard/ShareDialog";
import WidgetEditor, { type WidgetDraft } from "../components/dashboard/WidgetEditor";
import { WidgetBody, WidgetFrame } from "../components/dashboard/WidgetView";
import { ErrorNote, Loading, PageHeader, Spinner } from "../components/ui";
import { activeFilters, drillInto, toggleFilter, type Dashboard, type DashFilter, type FilterControl, type FilterOptions, type Widget, type WidgetResult } from "../lib/dashboards";
import { cellsFromPixels, COLS, gridHeight, moveTo, resizeTo, sameLayout, type Box } from "../lib/dashboardLayout";

const ROW = 88;           // px per grid row
const GAP = 12;

export default function DashboardView() {
  const id = Number(useParams().id);
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const datasets = useDatasets();
  const dash = useQuery({ queryKey: ["dashboard", id], queryFn: () => api.get<Dashboard>(`/dashboards/${id}`) });
  const [editing, setEditing] = useState(params.get("edit") === "1");
  const [layout, setLayout] = useState<Box[]>([]);
  const [filters, setFilters] = useState<DashFilter[]>([]);
  const [drill, setDrill] = useState<Record<string, string[]>>({});
  const [editor, setEditor] = useState<{ widget?: Widget } | null>(null);
  const [addFilter, setAddFilter] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [narrow, setNarrow] = useState(() => window.innerWidth < 768);
  const grid = useRef<HTMLDivElement>(null);
  const [gridW, setGridW] = useState(1000);

  useEffect(() => {
    const el = grid.current; if (!el) return;
    const ro = new ResizeObserver(() => { setGridW(el.clientWidth); setNarrow(window.innerWidth < 768); });
    ro.observe(el); return () => ro.disconnect();
  }, [dash.data]);
  useEffect(() => { if (dash.data && !editing) setLayout(dash.data.widgets.map(({ id, x, y, w, h }) => ({ id, x, y, w, h }))); }, [dash.data, editing]);
  useEffect(() => { if (dash.data && editing && !layout.length) setLayout(dash.data.widgets.map(({ id, x, y, w, h }) => ({ id, x, y, w, h }))); }, [dash.data, editing]); // eslint-disable-line react-hooks/exhaustive-deps

  const sent = useMemo(() => activeFilters(filters), [filters]);
  const data = useQuery({
    queryKey: ["dashboard-data", id, dash.data?.updated_at, dash.data?.widgets.length, sent, drill], enabled: !!dash.data, placeholderData: (p) => p,
    queryFn: () => api.post<{ widgets: Record<string, WidgetResult> }>(`/dashboards/${id}/data`, { filters: sent, drill }),
  });
  const refreshDash = () => { qc.invalidateQueries({ queryKey: ["dashboard", id] }); qc.invalidateQueries({ queryKey: ["dashboards"] }); };
  const saveLayout = useMutation({ mutationFn: (items: Box[]) => api.put<Dashboard>(`/dashboards/${id}/layout`, items), onSuccess: (d) => { qc.setQueryData(["dashboard", id], d); } });
  const patch = useMutation({ mutationFn: (b: Partial<Pick<Dashboard, "name" | "description" | "filters">>) => api.patch<Dashboard>(`/dashboards/${id}`, b), onSuccess: (d) => qc.setQueryData(["dashboard", id], d) });
  const addW = useMutation({ mutationFn: (d: WidgetDraft) => api.post<Widget>(`/dashboards/${id}/widgets`, d), onSuccess: () => { setLayout([]); refreshDash(); } });
  const editW = useMutation({ mutationFn: ({ wid, d }: { wid: number; d: WidgetDraft }) => api.put<Widget>(`/dashboards/${id}/widgets/${wid}`, d), onSuccess: refreshDash });
  const delW = useMutation({ mutationFn: (wid: number) => api.del(`/dashboards/${id}/widgets/${wid}`), onSuccess: () => { setLayout([]); refreshDash(); } });
  const pdf = useMutation({ mutationFn: () => api.download(`/dashboards/${id}/export.pdf`, "dashboard.pdf", { filters: sent, drill }) });

  // ---- drag & resize (pointer events; the pure maths lives in lib/dashboardLayout)
  const colW = (gridW + GAP) / COLS;
  const act = useRef<{ kind: "move" | "resize"; id: number; sx: number; sy: number; base: Box[]; orig: Box } | null>(null);
  const start = (kind: "move" | "resize", wid: number) => (e: React.PointerEvent) => {
    if (!editing || narrow || e.button > 0) return;
    e.preventDefault(); (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
    act.current = { kind, id: wid, sx: e.clientX, sy: e.clientY, base: layout, orig: layout.find((b) => b.id === wid)! };
  };
  const onMove = useCallback((e: PointerEvent) => {
    const a = act.current; if (!a) return;
    const { dx, dy } = cellsFromPixels(e.clientX - a.sx, e.clientY - a.sy, colW, ROW + GAP);
    setLayout(a.kind === "move" ? moveTo(a.base, a.id, a.orig.x + dx, a.orig.y + dy) : resizeTo(a.base, a.id, a.orig.w + dx, a.orig.h + dy));
  }, [colW]);
  useEffect(() => {
    const up = () => { act.current = null; };
    window.addEventListener("pointermove", onMove); window.addEventListener("pointerup", up); window.addEventListener("pointercancel", up);
    return () => { window.removeEventListener("pointermove", onMove); window.removeEventListener("pointerup", up); window.removeEventListener("pointercancel", up); };
  }, [onMove]);
  const keyMove = (wid: number) => (e: React.KeyboardEvent) => {
    if (!editing || narrow || !e.key.startsWith("Arrow")) return;
    e.preventDefault();
    const b = layout.find((x) => x.id === wid)!; const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key]!;
    setLayout(e.shiftKey ? resizeTo(layout, wid, b.w + d[0], b.h + d[1]) : moveTo(layout, wid, b.x + d[0], b.y + d[1]));
  };

  if (dash.isLoading) return <Loading />;
  if (!dash.data) return <ErrorNote error={dash.error} />;
  const d = dash.data;
  const widgets = d.widgets;
  const results = data.data?.widgets ?? {};
  const dirty = editing && !sameLayout(layout, widgets.map(({ id, x, y, w, h }) => ({ id, x, y, w, h })));
  const finishEdit = async (save: boolean) => {
    if (save && dirty) await saveLayout.mutateAsync(layout);
    setEditing(false); setLayout([]); params.delete("edit"); setParams(params, { replace: true });
  };
  const pick = (w: Widget) => (label: string) => {
    const r = results[String(w.id)];
    if (r?.kind !== "chart") return;
    if (r.drill.can_drill) { setDrill((s) => ({ ...s, [w.id]: drillInto(s[w.id] ?? [], label) })); return; }
    setFilters((f) => toggleFilter(f, { column: r.drill.dimension, op: "eq", value: label, source: w.id }));   // leaf level: cross-filter every other widget
  };
  const filterOwned = (c: FilterControl) => filters.find((f) => f.column === c.column && !f.source);
  const chips = filters.filter((f) => f.source);
  const filterCols = widgets.flatMap((w) => (w.dataset_id ? [w.dataset_id] : [])).filter((v, i, a) => a.indexOf(v) === i);

  return (
    <>
      <Link to="/dashboards" className="mb-3 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-brand-600"><ArrowLeft className="h-4 w-4" /> Dashboards</Link>
      <PageHeader title={d.name} subtitle={d.description || undefined} actions={<>
        <button className="btn-ghost" onClick={() => setSharing(true)} disabled={!widgets.length}><Share2 className="h-4 w-4" /> Share</button>
        <button className="btn-ghost" onClick={() => pdf.mutate()} disabled={pdf.isPending || !widgets.length}>{pdf.isPending ? <Spinner /> : <Download className="h-4 w-4" />} PDF</button>
        {editing ? <>
          <button className="btn-ghost" onClick={() => setEditor({})}><Plus className="h-4 w-4" /> Add widget</button>
          <button className="btn-ghost" onClick={() => finishEdit(false)}><X className="h-4 w-4" /> Cancel</button>
          <button className="btn-primary" onClick={() => finishEdit(true)} disabled={saveLayout.isPending}>{saveLayout.isPending ? <Spinner /> : <Save className="h-4 w-4" />} Done</button></>
          : <button className="btn-primary" onClick={() => setEditing(true)}><Pencil className="h-4 w-4" /> Edit dashboard</button>}</>} />
      <div className="mb-3 space-y-2"><ErrorNote error={pdf.error ?? saveLayout.error ?? addW.error ?? delW.error ?? patch.error} /></div>

      {(d.filters.length > 0 || chips.length > 0 || editing) && (
        <div className="card mb-4 p-3">
          <div className="flex flex-wrap items-end gap-3">
            <FilterIcon className="mb-2 h-4 w-4 text-slate-400" aria-hidden />
            {d.filters.map((c) => (
              <div key={c.column + c.dataset_id} className="flex items-end gap-1">
                <FilterField cacheKey={["filter-opts", id]} load={() => api.get<FilterOptions>(`/dashboards/${id}/filter-options?dataset_id=${c.dataset_id}&column=${encodeURIComponent(c.column)}`)} c={c} value={filterOwned(c)} onChange={(f) => setFilters((fs) => [...fs.filter((x) => x.column !== c.column || x.source), ...(f ? [f] : [])])} />
                {editing && <button className="mb-1.5 rounded p-1 text-slate-400 hover:text-red-600" aria-label={`Remove filter ${c.label || c.column}`} onClick={() => patch.mutate({ filters: d.filters.filter((x) => x !== c) })}><X className="h-3.5 w-3.5" /></button>}
              </div>))}
            {editing && <button className="btn-ghost mb-0.5 py-1" onClick={() => setAddFilter(!addFilter)}><Plus className="h-4 w-4" /> Filter</button>}
            {!d.filters.length && !editing && null}
            {(sent.length > 0 || Object.keys(drill).length > 0) && <button className="mb-1.5 text-xs text-brand-700 underline dark:text-brand-400" onClick={() => { setFilters([]); setDrill({}); }}>Reset all</button>}
          </div>
          {chips.length > 0 && <div className="mt-2 flex flex-wrap gap-2" aria-label="Active cross-filters">{chips.map((f) => (
            <span key={f.column} className="inline-flex items-center gap-1 rounded-full bg-brand-50 px-2.5 py-1 text-xs font-medium text-brand-800 dark:bg-brand-500/15 dark:text-brand-100">{f.column} = {String(f.value)}
              <button aria-label={`Clear filter ${f.column}`} onClick={() => setFilters((fs) => fs.filter((x) => x !== f))}><X className="h-3 w-3" /></button></span>))}</div>}
          {editing && addFilter && <AddFilter datasets={(datasets.data ?? []).filter((x) => filterCols.includes(x.id))} onAdd={(c) => { patch.mutate({ filters: [...d.filters, c] }); setAddFilter(false); }} />}
        </div>)}

      {!widgets.length ? (
        <div className="rounded-xl border border-dashed border-slate-300 px-6 py-14 text-center dark:border-white/15"><LayoutGrid className="mx-auto mb-3 h-7 w-7 text-brand-600" />
          <p className="font-medium">This dashboard is empty</p><p className="mt-1 text-sm text-slate-500">Add a KPI card, chart or table from one of your datasets.</p>
          <button className="btn-primary mt-4" onClick={() => { setEditing(true); setEditor({}); }}><Plus className="h-4 w-4" /> Add widget</button></div>
      ) : narrow ? (
        <div className="space-y-3">{[...widgets].sort((a, b) => a.y - b.y || a.x - b.x).map((w) => (
          <div key={w.id} style={{ height: Math.max(w.h, 3) * ROW }}><WidgetFrame widget={w} editing={false} onEdit={() => {}} onDelete={() => {}} dragProps={{}} onResizeDown={() => {}}>
            <WidgetBody result={results[String(w.id)]} loading={data.isFetching} onPick={pick(w)} onDrillBack={(v) => setDrill((s) => ({ ...s, [w.id]: v }))} /></WidgetFrame></div>))}</div>
      ) : (
        <div ref={grid} className="relative w-full" style={{ height: Math.max(gridHeight(layout), 1) * (ROW + GAP) }} data-testid="dashboard-grid">
          {widgets.map((w) => {
            const b = layout.find((x) => x.id === w.id) ?? w;
            return (
              <div key={w.id} className="absolute" style={{ left: b.x * colW, top: b.y * (ROW + GAP), width: b.w * colW - GAP, height: b.h * (ROW + GAP) - GAP, transition: act.current ? "none" : "left .15s, top .15s, width .15s, height .15s" }}>
                <WidgetFrame widget={w} editing={editing} onEdit={() => setEditor({ widget: w })} onDelete={() => confirm(`Remove "${w.title || "this widget"}"?`) && delW.mutate(w.id)}
                  dragProps={{ onPointerDown: start("move", w.id), onKeyDown: keyMove(w.id), tabIndex: editing ? 0 : undefined, "aria-label": editing ? `Move ${w.title || "widget"} with arrow keys, hold Shift to resize` : undefined }} onResizeDown={start("resize", w.id)}>
                  <WidgetBody result={results[String(w.id)]} loading={data.isFetching} onPick={editing ? undefined : pick(w)} onDrillBack={(v) => setDrill((s) => ({ ...s, [w.id]: v }))} />
                </WidgetFrame>
              </div>);
          })}
        </div>)}
      {narrow && editing && <p className="mt-3 text-xs text-slate-500">Rearranging widgets needs a wider screen. You can still add, edit or remove them here.</p>}
      {sharing && <ShareDialog dashboardId={id} onClose={() => setSharing(false)} />}
      {editor && <WidgetEditor datasets={datasets.data ?? []} initial={editor.widget} onClose={() => setEditor(null)}
        onSave={(draft) => (editor.widget ? editW.mutateAsync({ wid: editor.widget.id, d: draft }) : addW.mutateAsync(draft))} />}
    </>
  );
}

function AddFilter({ datasets, onAdd }: { datasets: { id: number; name: string }[]; onAdd: (c: FilterControl) => void }) {
  const [ds, setDs] = useState<number>(datasets[0]?.id ?? 0);
  const [col, setCol] = useState("");
  const cols = useQuery({ queryKey: ["preview-cols", ds], enabled: ds > 0, queryFn: () => api.get<{ columns: { name: string }[] }>(`/datasets/${ds}/preview?limit=1&offset=0`) });
  return (
    <div className="mt-3 flex flex-wrap items-end gap-3 border-t border-slate-100 pt-3 dark:border-white/5">
      <div><label className="label" htmlFor="af-ds">Data source</label><select id="af-ds" className="input py-1.5" value={ds} onChange={(e) => { setDs(Number(e.target.value)); setCol(""); }}>{datasets.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
      <div><label className="label" htmlFor="af-col">Column</label><select id="af-col" className="input py-1.5" value={col} onChange={(e) => setCol(e.target.value)}><option value="">Choose…</option>{cols.data?.columns.map((c) => <option key={c.name}>{c.name}</option>)}</select></div>
      <button className="btn-primary py-1.5" disabled={!col} onClick={() => onAdd({ column: col, label: col, dataset_id: ds })}>Add filter</button>
    </div>);
}
