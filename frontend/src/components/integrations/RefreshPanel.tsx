import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { api, ApiError } from "../../api/client";
import { ago } from "../../lib/format";
import { INTERVALS, statusTone, type Interval, type RefreshRun, type SourceInfo } from "../../lib/integrations";
import { Badge, Card, ErrorNote, Loading, Spinner } from "../ui";

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "—");

export default function RefreshPanel({ datasetId }: { datasetId: number }) {
  const qc = useQueryClient();
  const key = ["source", datasetId];
  const src = useQuery({ queryKey: key, queryFn: () => api.get<SourceInfo>(`/integrations/sources/${datasetId}`), retry: (n, e) => !(e instanceof ApiError && e.status === 404) && n < 2 });
  const hist = useQuery({ queryKey: ["source-history", datasetId], queryFn: () => api.get<{ runs: RefreshRun[] }>(`/integrations/sources/${datasetId}/history`), enabled: !!src.data });
  const after = () => { qc.invalidateQueries({ queryKey: key }); qc.invalidateQueries({ queryKey: ["source-history", datasetId] }); qc.invalidateQueries({ queryKey: ["dataset", datasetId] }); qc.invalidateQueries({ queryKey: ["preview", datasetId] }); qc.invalidateQueries({ queryKey: ["datasets"] }); };
  const save = useMutation({ mutationFn: (b: { interval: Interval; notify_on_failure: boolean }) => api.put<SourceInfo>(`/integrations/sources/${datasetId}`, b), onSuccess: (r) => { qc.setQueryData(key, r); } });
  const now = useMutation({ mutationFn: () => api.post(`/integrations/sources/${datasetId}/refresh`), onSuccess: after });

  if (src.isLoading) return <Loading />;
  if (!src.data) return <Card title="Data refresh"><p className="text-sm text-slate-500">This dataset is not linked to an external source, so there is nothing to refresh.</p></Card>;
  const s = src.data;
  return (
    <div className="space-y-5">
      <Card title="Data refresh" action={<button className="btn-primary py-1.5" disabled={now.isPending} onClick={() => now.mutate()}>{now.isPending ? <Spinner /> : <RefreshCw className="h-4 w-4" />} Refresh now</button>}>
        <p className="text-sm text-slate-600 dark:text-slate-300">{s.provider === "database" ? <>Source: database <span className="font-medium">{s.label}</span></> : <>Source: <span className="font-medium">{s.spreadsheet_name || "Google Sheet"}</span> · worksheet <span className="font-medium">{s.worksheet}</span></>}</p>
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <div><label className="label" htmlFor="rf-interval">Refresh schedule</label>
            <select id="rf-interval" className="input" value={s.interval} disabled={save.isPending} onChange={(e) => save.mutate({ interval: e.target.value as Interval, notify_on_failure: s.notify_on_failure })}>{INTERVALS.map((i) => <option key={i.value} value={i.value}>{i.label}</option>)}</select></div>
          <label className="flex items-center gap-2 pt-6 text-sm"><input type="checkbox" checked={s.notify_on_failure} onChange={(e) => save.mutate({ interval: s.interval, notify_on_failure: e.target.checked })} /> Email me if a refresh fails</label>
        </div>
        <dl className="mt-4 grid gap-3 text-sm sm:grid-cols-3">
          <div><dt className="text-slate-500">Last refresh</dt><dd className="font-medium">{when(s.last_run_at)}</dd></div>
          <div><dt className="text-slate-500">Next refresh</dt><dd className="font-medium">{s.interval === "off" ? "Manual only" : when(s.next_run_at)}</dd></div>
          <div><dt className="text-slate-500">Status</dt><dd><Badge tone={statusTone(s.last_status)}>{s.last_status}</Badge></dd></div>
        </dl>
        {s.last_error && <p className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-500/10 dark:text-red-300">{s.last_error}</p>}
        <div className="mt-3 space-y-2"><ErrorNote error={save.error ?? now.error} /></div>
      </Card>
      <Card title="Refresh history" pad={false}>
        {hist.isLoading ? <Loading /> : !hist.data?.runs.length ? <p className="p-4 text-sm text-slate-500">No refreshes yet.</p> : (
          <div className="overflow-x-auto"><table className="min-w-full">
            <thead><tr>{["When", "Trigger", "Result", "Rows", "Details"].map((h) => <th key={h} className="th">{h}</th>)}</tr></thead>
            <tbody>{hist.data.runs.map((r) => (
              <tr key={r.id}><td className="td whitespace-nowrap" title={when(r.started_at)}>{ago(r.started_at)}</td><td className="td capitalize">{r.trigger}</td>
                <td className="td"><Badge tone={statusTone(r.status)}>{r.status}</Badge></td>
                <td className="td tabular-nums">{r.rows != null ? r.rows.toLocaleString() : "—"}{r.rows_before != null && r.rows != null && r.rows !== r.rows_before ? <span className="ml-1 text-xs text-slate-500">({r.rows - r.rows_before > 0 ? "+" : ""}{(r.rows - r.rows_before).toLocaleString()})</span> : null}</td>
                <td className="td max-w-xs break-words text-slate-500">{r.error || (r.attempt > 1 ? `Attempt ${r.attempt}` : "")}</td></tr>))}</tbody>
          </table></div>)}
      </Card>
    </div>
  );
}
