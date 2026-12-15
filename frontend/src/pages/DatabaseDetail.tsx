import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Download, Key, MessageSquare, Play, RefreshCw, Table2, Eye, Wand2 } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import { Badge, Card, DataTable, ErrorNote, Loading, PageHeader, Spinner, Tabs } from "../components/ui";
import { ago } from "../lib/format";
import { INTERVALS, type Interval } from "../lib/integrations";
import { describeRel, relationsOf, selectAll, splitKey, statusTone, tableKey, type DbConnection, type DbSchema, type DbTable, type QueryLogItem, type QueryResult } from "../lib/databases";
import type { Dataset } from "../lib/types";

function SchemaTab({ id, schema, onQuery, onImport }: { id: number; schema: DbSchema; onQuery: (sql: string) => void; onImport: (keys: string[]) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const toggle = (k: string) => setPicked((p) => (p.includes(k) ? p.filter((x) => x !== k) : [...p, k]));
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div className="min-w-0 space-y-4">
        {schema.schemas.map((s) => (
          <Card key={s.name} title={`${s.name} · ${s.tables.length} table${s.tables.length === 1 ? "" : "s"}`} pad={false}>
            <ul className="divide-y divide-slate-100 dark:divide-white/5">{s.tables.map((t) => {
              const k = tableKey(s.name, t.name);
              return (
                <li key={k} className={open === k ? "bg-brand-50/60 dark:bg-brand-500/10" : ""}>
                  <div className="flex items-center gap-2 px-4 py-2">
                    <input type="checkbox" aria-label={`Select ${t.name} for import`} checked={picked.includes(k)} onChange={() => toggle(k)} />
                    <button className="flex min-w-0 flex-1 items-center gap-2 text-left text-sm font-medium hover:text-brand-600" onClick={() => setOpen(open === k ? null : k)}>
                      {t.kind === "view" ? <Eye className="h-4 w-4 shrink-0 text-slate-400" /> : <Table2 className="h-4 w-4 shrink-0 text-brand-600" />}<span className="truncate">{t.name}</span>
                      <span className="shrink-0 text-xs font-normal text-slate-500">{t.columns.length} cols{t.kind === "view" ? " · view" : ""}</span></button>
                  </div>
                </li>);
            })}</ul>
          </Card>))}
        {schema.truncated && <p className="text-xs text-slate-500">Only the first {schema.table_count} tables are shown.</p>}
        <div className="flex flex-wrap items-center gap-2"><button className="btn-primary" disabled={!picked.length} onClick={() => onImport(picked)}><Download className="h-4 w-4" /> Import {picked.length || ""} selected</button>
          <span className="text-xs text-slate-500">Imported tables become datasets you can analyse, chart, ask questions about and keep refreshed.</span></div>
      </div>
      <div className="min-w-0 space-y-4">
        {open ? (() => {
          const { schema: sn, table } = splitKey(open);
          const t = schema.schemas.find((s) => s.name === sn)?.tables.find((x) => x.name === table) as DbTable;
          const rel = relationsOf(schema.relationships, sn, table);
          return (
            <Card title={t.name} action={<button className="btn-ghost py-1" onClick={() => onQuery(selectAll(schema.dialect, sn, t.name))}><Play className="h-4 w-4" /> Query</button>}>
              <table className="min-w-full text-sm"><thead><tr><th className="th">Column</th><th className="th">Type</th><th className="th">Null</th></tr></thead>
                <tbody>{t.columns.map((c) => <tr key={c.name}><td className="td"><span className="flex items-center gap-1 font-medium">{c.pk && <Key className="h-3.5 w-3.5 text-amber-600" aria-label="Primary key" />}{c.name}</span></td><td className="td font-mono text-xs text-slate-500">{c.type}</td><td className="td text-xs text-slate-500">{c.nullable ? "yes" : "no"}</td></tr>)}</tbody></table>
              {(rel.references.length > 0 || rel.referencedBy.length > 0) && <div className="mt-3 space-y-1 text-xs">
                {rel.references.map((r, i) => <p key={`a${i}`}><Badge tone="brand">references</Badge> <span className="font-mono">{describeRel(r)}</span></p>)}
                {rel.referencedBy.map((r, i) => <p key={`b${i}`}><Badge>referenced by</Badge> <span className="font-mono">{describeRel(r)}</span></p>)}</div>}
            </Card>);
        })() : <Card title="Relationships"><p className="text-sm text-slate-500">Select a table to see its columns.</p>
          {schema.relationships.length > 0 ? <ul className="mt-3 space-y-1 text-xs">{schema.relationships.map((r, i) => <li key={i} className="font-mono">{describeRel(r)}</li>)}</ul> : <p className="mt-2 text-xs text-slate-500">No foreign keys were found.</p>}</Card>}
        <input type="hidden" value={id} readOnly />
      </div>
    </div>
  );
}

function QueryTab({ id, sql, setSql }: { id: number; sql: string; setSql: (s: string) => void }) {
  const qc = useQueryClient();
  const run = useMutation({ mutationFn: () => api.post<QueryResult>(`/databases/${id}/query`, { sql, max_rows: 1000 }), onSettled: () => qc.invalidateQueries({ queryKey: ["db-history", id] }) });
  const r = run.data;
  const rows = useMemo(() => (r ? r.rows.map((row) => Object.fromEntries(r.columns.map((c, i) => [c, row[i]]))) : []), [r]);
  return (
    <div className="space-y-4">
      <Card>
        <label className="label" htmlFor="db-sql">Read-only SQL</label>
        <textarea id="db-sql" className="input font-mono text-xs" rows={6} spellCheck={false} value={sql} onChange={(e) => setSql(e.target.value)} placeholder="SELECT region, SUM(amount) FROM orders GROUP BY region" onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") run.mutate(); }} />
        <div className="mt-2 flex flex-wrap items-center gap-3"><button className="btn-primary" disabled={!sql.trim() || run.isPending} onClick={() => run.mutate()}>{run.isPending ? <Spinner /> : <Play className="h-4 w-4" />} Run</button>
          <span className="text-xs text-slate-500">Only a single SELECT is accepted. Results are limited to 1,000 rows and a time limit applies. Ctrl+Enter runs.</span></div>
        <div className="mt-3"><ErrorNote error={run.error} /></div>
      </Card>
      {r && <Card title={`${r.row_count.toLocaleString()} row${r.row_count === 1 ? "" : "s"}${r.truncated ? " (limited)" : ""} · ${r.elapsed_ms} ms`} pad={false}>
        <div className="p-3"><DataTable columns={r.columns} rows={rows} maxHeight={420} /></div></Card>}
    </div>
  );
}

function ImportTab({ id, keys, schema, onDone }: { id: number; keys: string[]; schema: DbSchema; onDone: () => void }) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const [mode, setMode] = useState<"tables" | "query">(keys.length ? "tables" : "tables");
  const [query, setQuery] = useState("");
  const [name, setName] = useState("");
  const [interval, setInterval_] = useState<Interval>("1d");
  const [notify, setNotify] = useState(true);
  const [autoDash, setAutoDash] = useState(true);
  const imp = useMutation({
    mutationFn: async () => {
      const body = mode === "tables" ? { tables: keys.map((k) => { const { schema: s, table } = splitKey(k); return { schema: s, table }; }), interval, notify_on_failure: notify } : { query, name, interval, notify_on_failure: notify };
      const r = await api.post<{ datasets: Dataset[]; skipped: { table: string; error: string }[] }>(`/databases/${id}/import`, body);
      let dashboard: number | null = null;
      if (autoDash && r.datasets.length) dashboard = (await api.post<{ id: number }>("/dashboards/auto", { dataset_id: r.datasets[0].id })).id;
      return { ...r, dashboard };
    },
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["datasets"] }); qc.invalidateQueries({ queryKey: ["dashboards"] }); qc.invalidateQueries({ queryKey: ["overview"] }); if (r.dashboard) nav(`/dashboards/${r.dashboard}`); else onDone(); },
  });
  const tableCount = schema.table_count;
  return (
    <Card title="Import into DataPilot">
      <div className="mb-3 flex gap-2">{(["tables", "query"] as const).map((m) => <button key={m} className={mode === m ? "btn-primary" : "btn-ghost"} onClick={() => setMode(m)}>{m === "tables" ? `Selected tables (${keys.length})` : "Custom query"}</button>)}</div>
      {mode === "tables" ? (keys.length ? <ul className="mb-3 flex flex-wrap gap-2">{keys.map((k) => <li key={k}><Badge tone="brand">{splitKey(k).table}</Badge></li>)}</ul> : <p className="mb-3 text-sm text-slate-500">Select tables on the Schema tab first ({tableCount} available).</p>)
        : <div className="mb-3 space-y-3"><div><label className="label" htmlFor="imp-name">Dataset name</label><input id="imp-name" className="input" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} placeholder="Sales by region" /></div>
          <div><label className="label" htmlFor="imp-q">SELECT query</label><textarea id="imp-q" className="input font-mono text-xs" rows={4} value={query} onChange={(e) => setQuery(e.target.value)} /></div></div>}
      <div className="grid gap-3 sm:grid-cols-2">
        <div><label className="label" htmlFor="imp-int">Keep in sync</label><select id="imp-int" className="input" value={interval} onChange={(e) => setInterval_(e.target.value as Interval)}>{INTERVALS.map((i) => <option key={i.value} value={i.value}>{i.label}</option>)}</select></div>
        <label className="mt-6 flex items-center gap-2 text-sm"><input type="checkbox" checked={notify} onChange={(e) => setNotify(e.target.checked)} /> Email me if a refresh fails</label>
      </div>
      <label className="mt-3 flex items-center gap-2 text-sm"><input type="checkbox" checked={autoDash} onChange={(e) => setAutoDash(e.target.checked)} /> Also create a dashboard (KPIs, trend and breakdowns) from the first table</label>
      <div className="mt-3"><ErrorNote error={imp.error} /></div>
      {imp.data?.skipped.length ? <p className="mt-2 text-sm text-amber-700 dark:text-amber-300">Skipped: {imp.data.skipped.map((s) => `${s.table} (${s.error})`).join("; ")}</p> : null}
      <button className="btn-primary mt-4" disabled={imp.isPending || (mode === "tables" ? !keys.length : !query.trim() || !name.trim())} onClick={() => imp.mutate()}>{imp.isPending ? <Spinner /> : <Download className="h-4 w-4" />} Import</button>
    </Card>
  );
}

function HistoryTab({ id, onUse }: { id: number; onUse: (sql: string) => void }) {
  const q = useQuery({ queryKey: ["db-history", id], queryFn: () => api.get<{ items: QueryLogItem[] }>(`/databases/${id}/history`) });
  if (q.isLoading) return <Loading />;
  if (!q.data?.items.length) return <p className="text-sm text-slate-500">Nothing yet.</p>;
  return (
    <Card pad={false}><div className="overflow-x-auto"><table className="min-w-full"><thead><tr>{["When", "Action", "Statement", "Result", "Rows", "Time"].map((h) => <th key={h} className="th">{h}</th>)}</tr></thead>
      <tbody>{q.data.items.map((h) => (
        <tr key={h.id}><td className="td whitespace-nowrap" title={new Date(h.created_at).toLocaleString()}>{ago(h.created_at)}</td><td className="td capitalize">{h.kind}</td>
          <td className="td max-w-md"><code className="line-clamp-2 break-all text-xs">{h.sql || "—"}</code>{h.kind === "query" && h.sql && <button className="text-xs text-brand-700 underline dark:text-brand-400" onClick={() => onUse(h.sql)}>Reuse</button>}</td>
          <td className="td"><Badge tone={h.status === "ok" ? "green" : "red"}>{h.status}</Badge>{h.error && <p className="mt-1 max-w-xs break-words text-xs text-red-700 dark:text-red-300">{h.error}</p>}</td>
          <td className="td tabular-nums">{h.rows ?? "—"}</td><td className="td whitespace-nowrap tabular-nums">{h.duration_ms} ms</td></tr>))}</tbody></table></div></Card>
  );
}

export default function DatabaseDetail() {
  const id = Number(useParams().id);
  const qc = useQueryClient();
  const [tab, setTab] = useState<"schema" | "query" | "import" | "datasets" | "history">("schema");
  const [sql, setSql] = useState("");
  const [keys, setKeys] = useState<string[]>([]);
  const list = useQuery({ queryKey: ["databases"], queryFn: () => api.get<{ connections: DbConnection[] }>("/databases") });
  const conn = list.data?.connections.find((c) => c.id === id);
  const schema = useQuery({ queryKey: ["db-schema", id], enabled: !!conn, retry: false, queryFn: () => api.get<DbSchema>(`/databases/${id}/schema`) });
  const rescan = useMutation({ mutationFn: () => api.get<DbSchema>(`/databases/${id}/schema?refresh=true`), onSuccess: (s) => qc.setQueryData(["db-schema", id], s) });
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: () => api.get<Dataset[]>("/datasets") });
  const mine = (datasets.data ?? []).filter((d) => d.source_type === "database" && d.original_filename.startsWith(`${conn?.name}/`));
  const dash = useMutation({ mutationFn: (dsid: number) => api.post<{ id: number }>("/dashboards/auto", { dataset_id: dsid }), onSuccess: (d) => { qc.invalidateQueries({ queryKey: ["dashboards"] }); location.assign(`/dashboards/${d.id}`); } });
  if (list.isLoading) return <Loading />;
  if (!conn) return <ErrorNote error={list.error ?? new Error("Connection not found")} />;
  return (
    <>
      <Link to="/databases" className="mb-3 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-brand-600"><ArrowLeft className="h-4 w-4" /> Databases</Link>
      <PageHeader title={conn.name} subtitle={`${conn.label}${conn.host ? ` · ${conn.host}` : ""}${conn.database ? ` · ${conn.database}` : ""} · ${conn.server_version || "version unknown"}`}
        actions={<><Badge tone={statusTone(conn.status)}>{conn.status === "ok" ? "Connected" : conn.status}</Badge>
          <button className="btn-ghost" disabled={rescan.isPending} onClick={() => rescan.mutate()}>{rescan.isPending ? <Spinner /> : <RefreshCw className="h-4 w-4" />} Rescan schema</button></>} />
      <Tabs value={tab} onChange={setTab} tabs={[{ id: "schema", label: "Schema" }, { id: "query", label: "Query" }, { id: "import", label: `Import${keys.length ? ` · ${keys.length}` : ""}` }, { id: "datasets", label: `Imported${mine.length ? ` · ${mine.length}` : ""}` }, { id: "history", label: "History" }]} />
      {tab === "schema" && (schema.isLoading ? <Loading /> : schema.data ? <SchemaTab id={id} schema={schema.data} onQuery={(s) => { setSql(s); setTab("query"); }} onImport={(k) => { setKeys(k); setTab("import"); }} /> : <ErrorNote error={schema.error ?? rescan.error} />)}
      {tab === "query" && <QueryTab id={id} sql={sql} setSql={setSql} />}
      {tab === "import" && (schema.data ? <ImportTab id={id} keys={keys} schema={schema.data} onDone={() => setTab("datasets")} /> : <Loading />)}
      {tab === "datasets" && (!mine.length ? <p className="text-sm text-slate-500">Nothing imported from this connection yet.</p> : (
        <Card pad={false}><ul className="divide-y divide-slate-100 dark:divide-white/5">{mine.map((d) => (
          <li key={d.id} className="flex flex-wrap items-center gap-3 px-5 py-3"><div className="min-w-0 flex-1"><Link to={`/datasets/${d.id}`} className="font-medium hover:text-brand-600">{d.name}</Link><p className="text-xs text-slate-500">{d.row_count.toLocaleString()} rows · updated {ago(d.updated_at)}</p></div>
            <Link to={`/workspace?dataset=${d.id}&auto=1`} className="btn-ghost py-1"><Wand2 className="h-4 w-4" /> Analyse</Link>
            <Link to={`/chat?dataset=${d.id}`} className="btn-ghost py-1"><MessageSquare className="h-4 w-4" /> Ask</Link>
            <button className="btn-ghost py-1" disabled={dash.isPending} onClick={() => dash.mutate(d.id)}>{dash.isPending && dash.variables === d.id ? <Spinner /> : <Table2 className="h-4 w-4" />} Dashboard</button></li>))}</ul>
          <div className="px-5 pb-3"><ErrorNote error={dash.error} /></div></Card>))}
      {tab === "history" && <HistoryTab id={id} onUse={(s) => { setSql(s); setTab("query"); }} />}
    </>
  );
}
