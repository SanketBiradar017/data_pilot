import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FlaskConical, Info, Save, SlidersHorizontal, Trash2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { DatasetPicker, useDatasets } from "../components/DatasetPicker";
import { Card, Empty, ErrorNote, Loading, PageHeader, Spinner } from "../components/ui";
import { ScenarioControls } from "../components/whatif/ScenarioControls";
import { WhatIfInsights } from "../components/whatif/WhatIfInsights";
import { COLORS, WhatIfResults } from "../components/whatif/WhatIfResults";
import { useNumFmt } from "../lib/numfmt";
import type { WhatIfBaseline, WhatIfSaved, WhatIfSimulation } from "../lib/types";
import { DEFAULTS, KINDS, validate, withSuggestion, type Assumptions, type Kind } from "../lib/whatif";

const WINDOW_LABELS: Record<string, string> = { all: "All data", last_12: "Last 12 months", last_6: "Last 6 months", last_3: "Last 3 months" };
type Cols = { revenue: string; cost: string; quantity: string; date: string; window: string };
const EMPTY_COLS: Cols = { revenue: "", cost: "", quantity: "", date: "", window: "all" };
type Scn = Record<Kind, Assumptions>;

export default function WhatIf() {
  const [params] = useSearchParams();
  const qc = useQueryClient();
  const { mode } = useNumFmt();
  const { data: datasets = [], isLoading } = useDatasets();
  const tables = datasets.filter((d) => d.kind === "table");
  const [datasetId, setDatasetId] = useState<number | null>(params.get("dataset") ? Number(params.get("dataset")) : null);
  const [cols, setCols] = useState<Cols>(EMPTY_COLS);
  const [scn, setScn] = useState<Scn | null>(null);
  const [active, setActive] = useState<Kind>("expected");
  const [saveName, setSaveName] = useState("");
  const seeded = useRef<string>("");
  useEffect(() => { if (datasetId == null && tables.length) setDatasetId(tables[0].id); }, [tables, datasetId]);
  useEffect(() => { setCols(EMPTY_COLS); setScn(null); seeded.current = ""; }, [datasetId]);

  const query = useMemo(() => new URLSearchParams(Object.entries(cols).filter(([, v]) => v)).toString(), [cols]);
  const base = useQuery({
    queryKey: ["whatif-baseline", datasetId, query], enabled: datasetId != null, retry: false,
    queryFn: () => api.get<WhatIfBaseline>(`/whatif/baseline/${datasetId}?${query}`),
  });
  const b = base.data;
  const el = b ? b.elasticity.value ?? b.elasticity.assumed_default : -1;
  const hasCost = !!b?.columns.cost;

  const suggestAll = (bl: WhatIfBaseline): Scn => ({ worst: withSuggestion("worst", bl.suggest.worst, el), expected: withSuggestion("expected", bl.suggest.expected, el), best: withSuggestion("best", bl.suggest.best, el) });
  useEffect(() => {   // seed worst / expected / best once per dataset, from the data's own variability
    if (!b || datasetId == null) return;
    const key = `${datasetId}`;
    if (seeded.current === key) return;
    seeded.current = key;
    setScn(suggestAll(b));
    setCols((c) => ({ ...c, revenue: b.columns.revenue, cost: b.columns.cost ?? "", quantity: b.columns.quantity ?? "", date: b.columns.date ?? "" }));
  }, [b, datasetId]);   // eslint-disable-line react-hooks/exhaustive-deps

  const invalid = scn ? (Object.values(scn).map(validate).find(Boolean) ?? null) : null;
  const payload = scn && datasetId != null ? {
    dataset_id: datasetId, revenue: cols.revenue || null, cost: cols.cost || null, quantity: cols.quantity || null, date: cols.date || null, window: cols.window,
    scenarios: KINDS.map(({ kind, label }) => ({ name: label, kind, assumptions: scn[kind] })),
  } : null;

  const insights = useMutation({ mutationFn: () => api.post<WhatIfSimulation>("/whatif/simulate", { ...payload, number_mode: mode, narrative: true }) });
  const ranWith = useRef("");
  const sig = JSON.stringify(payload);
  const stale = insights.data != null && ranWith.current !== sig;
  const run = () => { ranWith.current = sig; insights.mutate(); };

  const saved = useQuery({ queryKey: ["whatif-saved", datasetId], enabled: datasetId != null, queryFn: () => api.get<WhatIfSaved[]>(`/whatif/saved?dataset_id=${datasetId}`) });
  const save = useMutation({ mutationFn: () => api.post<WhatIfSaved>("/whatif/saved", { ...payload, name: saveName.trim() }), onSuccess: () => { setSaveName(""); qc.invalidateQueries({ queryKey: ["whatif-saved"] }); } });
  const del = useMutation({ mutationFn: (id: number) => api.del(`/whatif/saved/${id}`), onSuccess: () => qc.invalidateQueries({ queryKey: ["whatif-saved"] }) });
  const load = (s: WhatIfSaved) => {
    const c = s.config, pick = (k: Kind) => ({ ...DEFAULTS, ...(c.scenarios.find((x) => x.kind === k)?.assumptions ?? {}) });
    setCols({ revenue: c.revenue ?? "", cost: c.cost ?? "", quantity: c.quantity ?? "", date: c.date ?? "", window: c.window });
    setScn({ worst: pick("worst"), expected: pick("expected"), best: pick("best") });
    insights.reset();
  };

  if (isLoading) return <Loading />;
  const colSelect = (label: string, k: keyof Cols, opts: string[], optional: boolean) => (
    <label className="block"><span className="label">{label}</span>
      <select className="input" value={cols[k]} onChange={(e) => { setCols({ ...cols, [k]: e.target.value }); insights.reset(); }}>
        {optional && <option value="">None</option>}{opts.map((o) => <option key={o} value={o}>{o}</option>)}</select></label>);

  return (
    <>
      <PageHeader title="What-if simulator" subtitle="Change price, volume, costs and discounts, then compare worst, expected and best outcomes with your actual performance."
        actions={<DatasetPicker value={datasetId} onChange={setDatasetId} kind="table" />} />
      {tables.length === 0 ? <Empty icon={FlaskConical} title="No tabular data yet" text="Upload a CSV, Excel or database table with revenue (and ideally cost and quantity) to simulate scenarios." />
        : !datasetId ? <p className="text-sm text-slate-500">Select a data source above.</p>
          : base.isLoading ? <Loading label="Reading your history…" /> : base.error ? <ErrorNote error={base.error} /> : b && scn && payload ? (
            <div className="space-y-5">
              <div className="flex items-start gap-3 rounded-xl border-2 border-dashed border-amber-400 bg-amber-50 p-4 text-amber-900 dark:border-amber-500/50 dark:bg-amber-500/10 dark:text-amber-200">
                <FlaskConical className="mt-0.5 h-5 w-5 shrink-0" />
                <div><p className="font-semibold">Actuals are real; scenarios are estimates</p><p className="text-sm">Scenario figures come from the assumptions you set and a simple demand model. They are not forecasts of what will happen.</p></div>
              </div>
              {b.notes.map((n, i) => <p key={i} className="flex items-start gap-2 rounded-lg bg-brand-50 px-3 py-2 text-sm text-brand-900 dark:bg-brand-500/10 dark:text-brand-100"><Info className="mt-0.5 h-4 w-4 shrink-0" />{n}</p>)}

              <Card title="Actual performance baseline" action={<span className="text-xs text-slate-500">{b.scope} · {b.rows.toLocaleString()} rows</span>}>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
                  {colSelect("Revenue column", "revenue", b.options.numeric, false)}
                  {colSelect("Cost column", "cost", b.options.numeric, true)}
                  {colSelect("Quantity column", "quantity", b.options.numeric, true)}
                  {colSelect("Date column", "date", b.options.date, true)}
                  <label className="block"><span className="label">Baseline period</span>
                    <select className="input" value={cols.window} onChange={(e) => { setCols({ ...cols, window: e.target.value }); insights.reset(); }} disabled={!b.columns.date}>
                      {b.options.windows.map((w) => <option key={w} value={w}>{WINDOW_LABELS[w] ?? w}</option>)}</select></label>
                </div>
                {base.isFetching && <p className="mt-2 flex items-center gap-2 text-xs text-slate-500"><Spinner /> Updating baseline…</p>}
              </Card>

              <Card title="Scenario controls" action={
                <div role="tablist" aria-label="Scenario" className="flex gap-1">
                  {KINDS.map(({ kind, label }) => <button key={kind} role="tab" aria-selected={active === kind} onClick={() => setActive(kind)}
                    className={`rounded-lg border px-3 py-1.5 text-sm font-medium transition ${active === kind ? "text-white" : "border-slate-300 text-slate-600 hover:border-slate-400 dark:border-white/15 dark:text-slate-300"}`}
                    style={active === kind ? { background: COLORS[kind], borderColor: COLORS[kind] } : undefined}>{label}</button>)}
                </div>}>
                <p className="mb-4 text-sm text-slate-500">{KINDS.find((k) => k.kind === active)!.text}. Drag a slider or type an exact value; everything below updates instantly.</p>
                <ScenarioControls key={active} value={scn[active]} onChange={(a) => setScn({ ...scn, [active]: a })} hasCost={hasCost} color={COLORS[active]}
                  onReset={() => setScn({ ...scn, [active]: { ...DEFAULTS, elasticity: el } })}
                  canSuggest={active !== "expected"} onSuggest={() => setScn({ ...scn, [active]: suggestAll(b)[active] })} />
                <p className="mt-4 text-xs text-slate-500">
                  {b.suggest.basis} Demand sensitivity starts at {el.toFixed(2)}: {b.elasticity.value != null ? "measured from how your own price and volume moved together." : "a typical assumption, because your data does not show a reliable price-volume pattern. Adjust it to match your market."}
                </p>
              </Card>

              {invalid ? <p role="alert" className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700 dark:bg-red-500/10 dark:text-red-300">{invalid}. Fix it to see results.</p>
                : <WhatIfResults actual0={b.actual} series={b.series} scenarios={scn} active={active} hasCost={hasCost} />}

              <WhatIfInsights data={insights.data} loading={insights.isPending} error={insights.error} stale={stale} disabled={!!invalid} onRun={run} />

              <Card title="Saved simulations">
                <div className="flex flex-wrap items-end gap-2">
                  <label className="block min-w-[220px] flex-1"><span className="label">Save the current setup</span>
                    <input className="input" value={saveName} maxLength={120} onChange={(e) => setSaveName(e.target.value)} placeholder="e.g. Q3 pricing plan" /></label>
                  <button type="button" className="btn-primary" disabled={!saveName.trim() || !!invalid || save.isPending} onClick={() => save.mutate()}><Save className="h-4 w-4" /> Save</button>
                </div>
                {save.error ? <div className="mt-3"><ErrorNote error={save.error} /></div> : null}
                {(saved.data ?? []).length > 0 && (
                  <ul className="mt-4 divide-y divide-slate-100 dark:divide-white/5">
                    {saved.data!.map((s) => (
                      <li key={s.id} className="flex items-center justify-between gap-3 py-2.5">
                        <div className="min-w-0"><p className="truncate text-sm font-medium">{s.name}</p><p className="text-xs text-slate-500">{WINDOW_LABELS[s.config.window] ?? s.config.window} · updated {new Date(s.updated_at).toLocaleDateString()}</p></div>
                        <div className="flex gap-2"><button type="button" className="btn-ghost !py-1" onClick={() => load(s)}><SlidersHorizontal className="h-4 w-4" /> Load</button>
                          <button type="button" aria-label={`Delete ${s.name}`} className="btn-ghost !py-1 text-red-600" onClick={() => del.mutate(s.id)}><Trash2 className="h-4 w-4" /></button></div>
                      </li>))}
                  </ul>)}
              </Card>
            </div>) : null}
    </>
  );
}
