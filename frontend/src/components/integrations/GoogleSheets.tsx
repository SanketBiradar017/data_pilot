import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, FileSpreadsheet, LogOut, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../../api/client";
import { googleResultMessage, INTERVALS, type GoogleStatus, type Interval, type SheetFile, type Worksheet } from "../../lib/integrations";
import type { Dataset } from "../../lib/types";
import { Badge, ErrorNote, Loading, Spinner } from "../ui";

const API = "/integrations/google";

function Picker({ connectionId }: { connectionId: number }) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const [term, setTerm] = useState("");
  const [sheet, setSheet] = useState<SheetFile | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [interval, setIntervalValue] = useState<Interval>("1d");
  const [notify, setNotify] = useState(true);
  useEffect(() => { const t = setTimeout(() => setTerm(q.trim()), 350); return () => clearTimeout(t); }, [q]);

  const files = useQuery({ queryKey: ["gs-files", connectionId, term], queryFn: () => api.get<{ files: SheetFile[] }>(`${API}/connections/${connectionId}/spreadsheets?q=${encodeURIComponent(term)}`) });
  const sheets = useQuery({ queryKey: ["gs-ws", connectionId, sheet?.id], enabled: !!sheet,
    queryFn: () => api.get<{ title: string; worksheets: Worksheet[] }>(`${API}/connections/${connectionId}/spreadsheets/${sheet!.id}/worksheets`) });
  const imp = useMutation({
    mutationFn: () => api.post<{ datasets: Dataset[] }>(`${API}/import`, { connection_id: connectionId, spreadsheet_id: sheet!.id, spreadsheet_name: sheet!.name, worksheets: picked, interval, notify_on_failure: notify }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["datasets"] }); qc.invalidateQueries({ queryKey: ["overview"] }); if (r.datasets.length === 1) nav(`/datasets/${r.datasets[0].id}`); else { setSheet(null); setPicked([]); } },
  });
  const toggle = (t: string) => setPicked((p) => (p.includes(t) ? p.filter((x) => x !== t) : [...p, t]));

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <div className="min-w-0">
        <label className="label" htmlFor="gs-search">Spreadsheets</label>
        <div className="relative"><Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
          <input id="gs-search" className="input pl-9" placeholder="Search your spreadsheets" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        <div className="mt-2 max-h-64 overflow-y-auto rounded-lg border border-slate-200 dark:border-white/10">
          {files.isLoading ? <Loading /> : files.error ? <div className="p-3"><ErrorNote error={files.error} /></div> : files.data?.files.length === 0 ? <p className="p-4 text-sm text-slate-500">No spreadsheets found.</p> : (
            <ul>{files.data?.files.map((f) => (
              <li key={f.id}><button type="button" onClick={() => { setSheet(f); setPicked([]); }}
                className={`flex w-full items-center gap-2 px-3 py-2 text-left text-sm hover:bg-slate-50 dark:hover:bg-white/5 ${sheet?.id === f.id ? "bg-brand-50 dark:bg-brand-500/10" : ""}`}>
                <FileSpreadsheet className="h-4 w-4 shrink-0 text-brand-600" /><span className="min-w-0 flex-1 truncate">{f.name}</span>
                {f.modified && <span className="shrink-0 text-xs text-slate-500">{new Date(f.modified).toLocaleDateString()}</span>}</button></li>))}</ul>)}
        </div>
      </div>
      <div className="min-w-0">
        <p className="label">Worksheets</p>
        {!sheet ? <p className="rounded-lg border border-dashed border-slate-300 p-4 text-sm text-slate-500 dark:border-white/15">Choose a spreadsheet to see its worksheets.</p>
          : sheets.isLoading ? <Loading /> : sheets.error ? <ErrorNote error={sheets.error} /> : (
            <div className="space-y-3">
              <ul className="rounded-lg border border-slate-200 dark:border-white/10">{sheets.data?.worksheets.map((w) => (
                <li key={w.id}><label className="flex cursor-pointer items-center gap-2 px-3 py-2 text-sm hover:bg-slate-50 dark:hover:bg-white/5">
                  <input type="checkbox" checked={picked.includes(w.title)} onChange={() => toggle(w.title)} />
                  <span className="min-w-0 flex-1 truncate">{w.title}</span>{w.rows != null && <span className="text-xs text-slate-500">{w.rows.toLocaleString()} × {w.columns}</span>}</label></li>))}</ul>
              <div className="grid gap-3 sm:grid-cols-2">
                <div><label className="label" htmlFor="gs-interval">Keep in sync</label>
                  <select id="gs-interval" className="input" value={interval} onChange={(e) => setIntervalValue(e.target.value as Interval)}>{INTERVALS.map((i) => <option key={i.value} value={i.value}>{i.label}</option>)}</select></div>
                <label className="mt-6 flex items-center gap-2 text-sm"><input type="checkbox" checked={notify} onChange={(e) => setNotify(e.target.checked)} /> Email me if a refresh fails</label>
              </div>
              <ErrorNote error={imp.error} />
              <button className="btn-primary" disabled={!picked.length || imp.isPending} onClick={() => imp.mutate()}>{imp.isPending ? <Spinner /> : <FileSpreadsheet className="h-4 w-4" />} Import {picked.length || ""} worksheet{picked.length === 1 ? "" : "s"}</button>
            </div>)}
      </div>
    </div>
  );
}

export default function GoogleSheets() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const result = googleResultMessage(params.get("google"));
  const st = useQuery({ queryKey: ["gs-status"], queryFn: () => api.get<GoogleStatus>(`${API}/status`) });
  const connect = useMutation({ mutationFn: () => api.get<{ url: string }>(`${API}/connect`), onSuccess: (r) => { window.location.href = r.url; } });
  const disconnect = useMutation({ mutationFn: (id: number) => api.del(`${API}/connections/${id}`), onSuccess: () => { qc.invalidateQueries({ queryKey: ["gs-status"] }); qc.invalidateQueries({ queryKey: ["datasets"] }); } });
  const [active, setActive] = useState<number | null>(null);
  useEffect(() => { if (result?.tone === "ok") qc.invalidateQueries({ queryKey: ["gs-status"] }); }, [result?.tone, qc]);

  if (st.isLoading) return <Loading />;
  if (!st.data) return <ErrorNote error={st.error} />;
  const conns = st.data.connections;
  const current = conns.find((c) => c.id === active && c.status === "active") ?? conns.find((c) => c.status === "active");
  return (
    <div className="space-y-4">
      {result && <div role="status" className={`flex items-center justify-between rounded-lg border px-3 py-2 text-sm ${result.tone === "ok" ? "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300" : "border-red-200 bg-red-50 text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300"}`}>
        <span className="flex items-center gap-2">{result.tone === "ok" && <CheckCircle2 className="h-4 w-4" />}{result.text}</span>
        <button className="text-xs underline" onClick={() => { params.delete("google"); setParams(params, { replace: true }); }}>Dismiss</button></div>}
      <p className="text-sm text-slate-500">Import a Google Sheet and keep it fresh automatically. DataPilot only asks for read-only access, so it can never change your spreadsheets.</p>
      {!st.data.configured ? (
        <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
          Google Sheets is not set up on this server yet. An administrator needs to add a Google OAuth client (<code>GOOGLE_CLIENT_ID</code> and <code>GOOGLE_CLIENT_SECRET</code>) and allow this redirect address: <code className="break-all">{st.data.redirect_uri}</code></div>
      ) : (
        <>
          {conns.length > 0 && <ul className="space-y-2">{conns.map((c) => (
            <li key={c.id} className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm dark:border-white/10">
              <span className="min-w-0 flex-1 truncate font-medium">{c.email}</span>
              <Badge tone={c.status === "active" ? "green" : "red"}>{c.status === "active" ? "Connected" : "Needs reconnecting"}</Badge>
              {c.status !== "active" && <button className="btn-ghost py-1" onClick={() => connect.mutate()}>Reconnect</button>}
              {c.status === "active" && conns.filter((x) => x.status === "active").length > 1 && <button className="btn-ghost py-1" onClick={() => setActive(c.id)}>Use</button>}
              <button className="rounded p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600" aria-label={`Disconnect ${c.email}`}
                onClick={() => confirm(`Disconnect ${c.email}? Imported datasets keep their data but stop refreshing.`) && disconnect.mutate(c.id)}><LogOut className="h-4 w-4" /></button></li>))}</ul>}
          <ErrorNote error={connect.error ?? disconnect.error} />
          {current ? <Picker key={current.id} connectionId={current.id} /> : <button className="btn-primary" onClick={() => connect.mutate()} disabled={connect.isPending}>{connect.isPending ? <Spinner /> : <FileSpreadsheet className="h-4 w-4" />} Connect Google account</button>}
          {current && <button className="text-xs text-brand-700 underline dark:text-brand-400" onClick={() => connect.mutate()}>Connect another Google account</button>}
        </>
      )}
    </div>
  );
}
