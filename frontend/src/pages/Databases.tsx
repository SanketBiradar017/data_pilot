import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Plug, Plus, RefreshCw, Server, ShieldCheck, Trash2, XCircle } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { Badge, Card, Empty, ErrorNote, Loading, PageHeader, Spinner } from "../components/ui";
import { ago } from "../lib/format";
import { defaultPort, SSL_MODES, statusTone, type DbConnection, type DbList, type Dialect } from "../lib/databases";

function AddConnection({ list, onDone }: { list: DbList; onDone: () => void }) {
  const qc = useQueryClient();
  const [dialect, setDialect] = useState<Dialect>("postgresql");
  const [mode, setMode] = useState<"fields" | "url">("fields");
  const [f, setF] = useState({ name: "", host: "", port: "", database: "", username: "", password: "", ssl_mode: "prefer", url: "" });
  const file = useRef<HTMLInputElement>(null);
  const body = () => (mode === "url" ? { name: f.name, url: f.url } : { name: f.name, dialect, host: f.host, port: f.port ? Number(f.port) : null, database: f.database, username: f.username, password: f.password, ssl_mode: f.ssl_mode });
  const test = useMutation({ mutationFn: () => api.post<{ ok: boolean; version: string; latency_ms: number }>("/databases/test", body()) });
  const save = useMutation({
    mutationFn: async () => {
      if (dialect === "sqlite") { const fd = new FormData(); fd.append("name", f.name); fd.append("file", file.current!.files![0]); return api.upload2<DbConnection>("/databases/sqlite", fd); }
      return api.post<DbConnection>("/databases", body());
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["databases"] }); onDone(); },
  });
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => { setF({ ...f, [k]: e.target.value }); test.reset(); };
  const submit = (e: FormEvent) => { e.preventDefault(); save.mutate(); };
  const isSqlite = dialect === "sqlite";
  return (
    <Card title="Connect a database" className="mb-6">
      <form onSubmit={submit} className="space-y-3">
        <div className="flex flex-wrap gap-2" role="tablist" aria-label="Database type">
          {list.dialects.map((d) => <button type="button" key={d.id} role="tab" aria-selected={dialect === d.id} onClick={() => { setDialect(d.id); test.reset(); }} className={dialect === d.id ? "btn-primary" : "btn-ghost"}>{d.label}</button>)}
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <div><label className="label" htmlFor="db-name">Connection name</label><input id="db-name" required className="input" maxLength={80} value={f.name} onChange={set("name")} placeholder="Production warehouse" /></div>
          {isSqlite ? <div><label className="label" htmlFor="db-file">SQLite file</label><input id="db-file" ref={file} required type="file" accept=".db,.sqlite,.sqlite3" className="input" /></div>
            : <div className="flex items-end"><div className="inline-flex rounded-lg border border-slate-200 p-0.5 dark:border-white/10">{(["fields", "url"] as const).map((m) => <button type="button" key={m} onClick={() => setMode(m)} className={`rounded-md px-3 py-1.5 text-sm ${mode === m ? "bg-brand-600 text-on-brand" : "text-slate-600 dark:text-slate-300"}`}>{m === "fields" ? "Details" : "Connection URL"}</button>)}</div></div>}
        </div>
        {!isSqlite && mode === "url" && <div><label className="label" htmlFor="db-url">Connection URL</label><input id="db-url" required className="input font-mono text-xs" autoComplete="off" value={f.url} onChange={set("url")} placeholder="postgresql://user:password@host:5432/database" /></div>}
        {!isSqlite && mode === "fields" && (
          <div className="grid gap-3 sm:grid-cols-6">
            <div className="sm:col-span-3"><label className="label" htmlFor="db-host">Host</label><input id="db-host" required className="input" value={f.host} onChange={set("host")} placeholder="db.example.com" /></div>
            <div className="sm:col-span-1"><label className="label" htmlFor="db-port">Port</label><input id="db-port" type="number" className="input" value={f.port} onChange={set("port")} placeholder={String(defaultPort(dialect) ?? "")} /></div>
            <div className="sm:col-span-2"><label className="label" htmlFor="db-db">Database</label><input id="db-db" required={dialect !== "mysql"} className="input" value={f.database} onChange={set("database")} /></div>
            <div className="sm:col-span-2"><label className="label" htmlFor="db-user">User</label><input id="db-user" required autoComplete="off" className="input" value={f.username} onChange={set("username")} /></div>
            <div className="sm:col-span-2"><label className="label" htmlFor="db-pw">Password</label><input id="db-pw" type="password" autoComplete="new-password" className="input" value={f.password} onChange={set("password")} /></div>
            <div className="sm:col-span-2"><label className="label" htmlFor="db-ssl">Encryption</label><select id="db-ssl" className="input" value={f.ssl_mode} onChange={set("ssl_mode")}>{SSL_MODES.map((s) => <option key={s.v} value={s.v}>{s.l}</option>)}</select></div>
          </div>)}
        <p className="flex items-start gap-2 text-xs text-slate-500"><ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-brand-600" />
          <span>Credentials are encrypted at rest and never shown again. DataPilot only reads: queries are validated as read-only SELECTs, run with a timeout and a row limit{dialect === "mssql" ? ". SQL Server has no read-only session mode, so please use a login that only has read permission" : ""}.
            {!list.policy.allow_private_hosts && !isSqlite && " This server connects to databases on the public internet only; ask your administrator if yours is on a private network."}</span></p>
        {test.data && <p role="status" className="flex items-center gap-2 text-sm text-emerald-700 dark:text-emerald-300"><CheckCircle2 className="h-4 w-4" /> Connected: {test.data.version} ({test.data.latency_ms} ms)</p>}
        <ErrorNote error={test.error ?? save.error} />
        <div className="flex flex-wrap gap-2">
          {!isSqlite && <button type="button" className="btn-ghost" disabled={test.isPending || save.isPending} onClick={() => test.mutate()}>{test.isPending ? <Spinner /> : <Plug className="h-4 w-4" />} Test connection</button>}
          <button className="btn-primary" disabled={save.isPending || !f.name.trim()}>{save.isPending ? <Spinner /> : <Plus className="h-4 w-4" />} Save connection</button>
          <button type="button" className="btn-ghost" onClick={onDone}>Cancel</button>
        </div>
      </form>
    </Card>
  );
}

export default function Databases() {
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const list = useQuery({ queryKey: ["databases"], queryFn: () => api.get<DbList>("/databases") });
  const del = useMutation({ mutationFn: (id: number) => api.del(`/databases/${id}`), onSuccess: () => { qc.invalidateQueries({ queryKey: ["databases"] }); qc.invalidateQueries({ queryKey: ["datasets"] }); } });
  const retest = useMutation({ mutationFn: (id: number) => api.post<{ ok: boolean }>(`/databases/${id}/test`), onSuccess: () => qc.invalidateQueries({ queryKey: ["databases"] }) });
  if (list.isLoading) return <Loading />;
  if (!list.data) return <ErrorNote error={list.error} />;
  const conns = list.data.connections;
  return (
    <>
      <PageHeader title="Databases" subtitle="Connect PostgreSQL, MySQL, SQL Server or SQLite and analyse live business data without uploading files."
        actions={!adding && <button className="btn-primary" onClick={() => setAdding(true)}><Plus className="h-4 w-4" /> Add connection</button>} />
      {(adding || !conns.length) && <AddConnection list={list.data} onDone={() => setAdding(false)} />}
      <ErrorNote error={del.error ?? retest.error} />
      {!conns.length && !adding ? <Empty icon={Server} title="No database connections" text="Add one to browse its tables, run read-only queries, and turn tables into dashboards." /> : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{conns.map((c) => (
          <Card key={c.id}>
            <div className="flex items-start justify-between gap-2">
              <Link to={`/databases/${c.id}`} className="min-w-0"><h2 className="truncate font-semibold hover:text-brand-600">{c.name}</h2>
                <p className="truncate text-xs text-slate-500">{c.label}{c.host ? ` · ${c.host}` : ""}{c.database ? ` · ${c.database}` : ""}</p></Link>
              <Badge tone={statusTone(c.status)}>{c.status === "ok" ? "Connected" : c.status === "error" ? "Error" : "Untested"}</Badge>
            </div>
            {c.status === "error" && c.last_error && <p className="mt-2 flex items-start gap-1 text-sm text-red-700 dark:text-red-300"><XCircle className="mt-0.5 h-4 w-4 shrink-0" />{c.last_error}</p>}
            <p className="mt-2 truncate text-xs text-slate-500">{c.server_version || "—"}{c.last_checked_at ? ` · checked ${ago(c.last_checked_at)}` : ""}</p>
            <div className="mt-3 flex flex-wrap gap-2">
              <Link to={`/databases/${c.id}`} className="btn-primary py-1.5">Open</Link>
              <button className="btn-ghost py-1.5" disabled={retest.isPending} onClick={() => retest.mutate(c.id)}>{retest.isPending && retest.variables === c.id ? <Spinner /> : <RefreshCw className="h-4 w-4" />} Test</button>
              <button className="ml-auto rounded p-2 text-slate-400 hover:bg-red-50 hover:text-red-600" aria-label={`Disconnect ${c.name}`}
                onClick={() => confirm(`Disconnect "${c.name}"? Datasets already imported keep their data but stop refreshing.`) && del.mutate(c.id)}><Trash2 className="h-4 w-4" /></button>
            </div>
          </Card>))}</div>)}
    </>
  );
}
