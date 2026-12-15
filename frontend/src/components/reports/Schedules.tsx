import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, ChevronDown, Pause, Pencil, Play, Plus, Send, Trash2, X } from "lucide-react";
import { useState, type FormEvent } from "react";
import { api } from "../../api/client";
import { ago, bytes } from "../../lib/format";
import { parseEmails, type DashboardSummary } from "../../lib/dashboards";
import { browserZone, describeSchedule, FORMAT_LABEL, statusTone, timeZones, WEEKDAYS, type Delivery, type Frequency, type ReportFormat, type Schedule, type ScheduleInput } from "../../lib/schedules";
import { useDatasets } from "../DatasetPicker";
import { Badge, Card, Empty, ErrorNote, Loading, Spinner } from "../ui";

function History({ id }: { id: number }) {
  const q = useQuery({ queryKey: ["deliveries", id], queryFn: () => api.get<{ deliveries: Delivery[] }>(`/report-schedules/${id}/deliveries`) });
  if (q.isLoading) return <Loading />;
  if (!q.data?.deliveries.length) return <p className="px-5 pb-4 text-sm text-slate-500">Nothing sent yet.</p>;
  return (
    <div className="overflow-x-auto px-2 pb-3"><table className="min-w-full"><thead><tr>{["When", "Trigger", "Result", "Recipients", "Attachments"].map((h) => <th key={h} className="th">{h}</th>)}</tr></thead>
      <tbody>{q.data.deliveries.map((d) => (
        <tr key={d.id}><td className="td whitespace-nowrap" title={new Date(d.started_at).toLocaleString()}>{ago(d.started_at)}</td><td className="td capitalize">{d.trigger}{d.attempt > 1 ? ` · attempt ${d.attempt}` : ""}</td>
          <td className="td"><Badge tone={statusTone(d.status)}>{d.status}</Badge></td>
          <td className="td min-w-[12rem] max-w-md break-words text-xs">{d.results.length ? d.results.map((r) => <span key={r.email} className={`block ${r.ok ? "" : "text-red-600 dark:text-red-300"}`}>{r.ok ? "✓" : "✗"} {r.email}{r.ok ? "" : ` (${r.error || "failed"})`}</span>) : <span className="text-red-600 dark:text-red-300">{d.error}</span>}</td>
          <td className="td whitespace-nowrap text-xs text-slate-500">{d.attachments.map((a) => `${a.name.split(".").pop()?.toUpperCase()} ${bytes(a.bytes)}`).join(", ") || "—"}</td></tr>))}</tbody></table></div>);
}

function ScheduleForm({ initial, onClose }: { initial?: Schedule; onClose: () => void }) {
  const qc = useQueryClient();
  const dashboards = useQuery({ queryKey: ["dashboards"], queryFn: () => api.get<DashboardSummary[]>("/dashboards") });
  const datasets = useDatasets();
  const tables = (datasets.data ?? []).filter((d) => d.kind === "table");
  const [name, setName] = useState(initial?.name ?? "");
  const [srcType, setSrcType] = useState<"dashboard" | "dataset">(initial?.source.type ?? "dashboard");
  const [srcId, setSrcId] = useState<number>(initial?.source.id ?? 0);
  const [frequency, setFrequency] = useState<Frequency>(initial?.frequency ?? "weekly");
  const [time, setTime] = useState(initial?.time_of_day ?? "08:00");
  const [weekday, setWeekday] = useState(initial?.weekday ?? 0);
  const [dom, setDom] = useState(initial?.day_of_month ?? 1);
  const [tz, setTz] = useState(initial?.timezone ?? browserZone());
  const [formats, setFormats] = useState<ReportFormat[]>(initial?.formats ?? ["pdf"]);
  const [emails, setEmails] = useState((initial?.recipients ?? []).join(", "));
  const [subject, setSubject] = useState(initial?.subject ?? "");
  const [message, setMessage] = useState(initial?.message ?? "");
  const parsed = parseEmails(emails);
  const options = srcType === "dashboard" ? (dashboards.data ?? []).map((d) => ({ id: d.id, name: d.name })) : tables.map((d) => ({ id: d.id, name: d.name }));
  const chosen = options.some((o) => o.id === srcId) ? srcId : options[0]?.id ?? 0;
  const save = useMutation({
    mutationFn: () => {
      const b: ScheduleInput = { name, [srcType === "dashboard" ? "dashboard_id" : "dataset_id"]: chosen, frequency, time_of_day: time, weekday, day_of_month: dom, timezone: tz, formats, recipients: parsed.ok, subject, message, enabled: initial?.enabled ?? true };
      return initial ? api.put<Schedule>(`/report-schedules/${initial.id}`, b) : api.post<Schedule>("/report-schedules", b);
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["schedules"] }); onClose(); },
  });
  const toggle = (f: ReportFormat) => setFormats((c) => (c.includes(f) ? c.filter((x) => x !== f) : [...c, f]));
  const submit = (e: FormEvent) => { e.preventDefault(); save.mutate(); };
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4" role="dialog" aria-modal="true" aria-label={initial ? "Edit scheduled report" : "New scheduled report"}>
      <form onSubmit={submit} className="card my-8 w-full max-w-xl space-y-3 p-5">
        <div className="flex items-center justify-between"><h2 className="text-lg font-semibold">{initial ? "Edit scheduled report" : "New scheduled report"}</h2><button type="button" onClick={onClose} aria-label="Close" className="rounded p-1 hover:bg-slate-100 dark:hover:bg-white/10"><X className="h-5 w-5" /></button></div>
        <div><label className="label" htmlFor="sr-name">Name</label><input id="sr-name" required className="input" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} placeholder="Weekly sales summary" /></div>
        <div className="grid gap-3 sm:grid-cols-2">
          <div><label className="label" htmlFor="sr-type">Report of</label><select id="sr-type" className="input" value={srcType} onChange={(e) => { setSrcType(e.target.value as "dashboard" | "dataset"); setSrcId(0); }}><option value="dashboard">A dashboard</option><option value="dataset">A dataset</option></select></div>
          <div><label className="label" htmlFor="sr-src">{srcType === "dashboard" ? "Dashboard" : "Dataset"}</label><select id="sr-src" className="input" value={chosen} onChange={(e) => setSrcId(Number(e.target.value))}>{options.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></div>
        </div>
        <div className="grid gap-3 sm:grid-cols-3">
          <div><label className="label" htmlFor="sr-freq">Repeat</label><select id="sr-freq" className="input" value={frequency} onChange={(e) => setFrequency(e.target.value as Frequency)}><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option></select></div>
          {frequency === "weekly" && <div><label className="label" htmlFor="sr-wd">On</label><select id="sr-wd" className="input" value={weekday} onChange={(e) => setWeekday(Number(e.target.value))}>{WEEKDAYS.map((d, i) => <option key={d} value={i}>{d}</option>)}</select></div>}
          {frequency === "monthly" && <div><label className="label" htmlFor="sr-dom">Day of month</label><select id="sr-dom" className="input" value={dom} onChange={(e) => setDom(Number(e.target.value))}>{Array.from({ length: 28 }, (_, i) => <option key={i + 1}>{i + 1}</option>)}</select></div>}
          <div><label className="label" htmlFor="sr-time">At</label><input id="sr-time" type="time" required className="input" value={time} onChange={(e) => setTime(e.target.value)} /></div>
          <div className="sm:col-span-3"><label className="label" htmlFor="sr-tz">Time zone</label><select id="sr-tz" className="input" value={tz} onChange={(e) => setTz(e.target.value)}>{(timeZones().includes(tz) ? timeZones() : [tz, ...timeZones()]).map((z) => <option key={z}>{z}</option>)}</select></div>
        </div>
        <fieldset className="flex flex-wrap gap-x-5 gap-y-2 text-sm"><legend className="label">Attach</legend>
          {(Object.keys(FORMAT_LABEL) as ReportFormat[]).map((f) => <label key={f} className="flex items-center gap-2"><input type="checkbox" checked={formats.includes(f)} onChange={() => toggle(f)} /> {FORMAT_LABEL[f]}</label>)}</fieldset>
        <div><label className="label" htmlFor="sr-to">Recipients</label><textarea id="sr-to" required className="input" rows={2} value={emails} onChange={(e) => setEmails(e.target.value)} placeholder="ana@company.com, ben@company.com" />
          <p className="mt-1 text-xs text-slate-500">Up to 20 addresses, separated by commas or spaces.</p>
          {parsed.bad.length > 0 && <p role="alert" className="mt-1 text-xs text-red-600">Not valid: {parsed.bad.join(", ")}</p>}</div>
        <div className="grid gap-3 sm:grid-cols-2">
          <div><label className="label" htmlFor="sr-sub">Email subject (optional)</label><input id="sr-sub" className="input" maxLength={200} value={subject} onChange={(e) => setSubject(e.target.value)} /></div>
          <div><label className="label" htmlFor="sr-msg">Message (optional)</label><input id="sr-msg" className="input" maxLength={500} value={message} onChange={(e) => setMessage(e.target.value)} /></div>
        </div>
        <ErrorNote error={save.error} />
        <div className="flex justify-end gap-2"><button type="button" className="btn-ghost" onClick={onClose}>Cancel</button>
          <button className="btn-primary" disabled={save.isPending || !name.trim() || !chosen || !formats.length || !parsed.ok.length || parsed.bad.length > 0}>{save.isPending && <Spinner />} {initial ? "Save" : "Create schedule"}</button></div>
      </form>
    </div>
  );
}

export default function Schedules() {
  const qc = useQueryClient();
  const [form, setForm] = useState<{ item?: Schedule } | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const list = useQuery({ queryKey: ["schedules"], queryFn: () => api.get<Schedule[]>("/report-schedules") });
  const refresh = () => { qc.invalidateQueries({ queryKey: ["schedules"] }); qc.invalidateQueries({ queryKey: ["deliveries"] }); };
  const del = useMutation({ mutationFn: (id: number) => api.del(`/report-schedules/${id}`), onSuccess: refresh });
  const toggle = useMutation({ mutationFn: (s: Schedule) => api.post<Schedule>(`/report-schedules/${s.id}/enabled?enabled=${!s.enabled}`), onSuccess: refresh });
  const send = useMutation({ mutationFn: (s: Schedule) => api.post<Delivery>(`/report-schedules/${s.id}/send-now`), onSuccess: (d, s) => { setOpen(s.id); setNote(d.status === "success" ? `Sent "${s.name}" to ${d.results.length} recipient(s).` : `Could not send everything: ${d.error || d.results.filter((r) => !r.ok).map((r) => `${r.email} (${r.error})`).join(", ")}`); refresh(); } });
  return (
    <>
      <div className="mb-4 flex items-center justify-between gap-3"><p className="text-sm text-slate-500">Email a dashboard or dataset report to your team on a schedule, as PDF, Excel or CSV. Sending uses the email server configured by your administrator.</p>
        <button className="btn-primary shrink-0" onClick={() => setForm({})}><Plus className="h-4 w-4" /> New schedule</button></div>
      <ErrorNote error={del.error ?? toggle.error ?? send.error} />
      {note && <div role="status" className="mb-3 rounded-lg border border-slate-200 px-3 py-2 text-sm dark:border-white/10">{note} <button className="ml-2 underline" onClick={() => setNote(null)}>Dismiss</button></div>}
      {list.isLoading ? <Loading /> : list.error ? <ErrorNote error={list.error} /> : !list.data?.length ? (
        <Empty icon={CalendarClock} title="No scheduled reports" text="Create one to have a dashboard or dataset report emailed automatically." />
      ) : (
        <div className="space-y-4">{list.data.map((s) => (
          <Card key={s.id} pad={false}>
            <div className="flex flex-wrap items-start gap-3 px-5 py-4">
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-center gap-2 font-medium"><span className="truncate">{s.name}</span><Badge tone={s.enabled ? statusTone(s.last_status) : "slate"}>{s.enabled ? s.last_status : "paused"}</Badge></p>
                <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">{describeSchedule(s)}</p>
                <p className="break-words text-xs text-slate-500">{s.source.type === "dashboard" ? "Dashboard" : "Dataset"}: {s.source.name} · {s.formats.map((f) => FORMAT_LABEL[f]).join(", ")} · to {s.recipients.join(", ")}</p>
                <p className="text-xs text-slate-500">{s.enabled && s.next_run_at ? `Next: ${new Date(s.next_run_at).toLocaleString()}` : "Not scheduled"}{s.last_run_at ? ` · last sent ${ago(s.last_run_at)}` : ""}</p>
              </div>
              <div className="flex flex-wrap items-center gap-1">
                <button className="btn-ghost py-1" disabled={send.isPending} onClick={() => send.mutate(s)}>{send.isPending && send.variables?.id === s.id ? <Spinner /> : <Send className="h-4 w-4" />} Send now</button>
                <button className="rounded p-2 text-slate-400 hover:text-brand-600" aria-label={s.enabled ? `Pause ${s.name}` : `Resume ${s.name}`} onClick={() => toggle.mutate(s)}>{s.enabled ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}</button>
                <button className="rounded p-2 text-slate-400 hover:text-brand-600" aria-label={`Edit ${s.name}`} onClick={() => setForm({ item: s })}><Pencil className="h-4 w-4" /></button>
                <button className="rounded p-2 text-slate-400 hover:bg-red-50 hover:text-red-600" aria-label={`Delete ${s.name}`} onClick={() => confirm(`Delete "${s.name}"? Its delivery history is deleted too.`) && del.mutate(s.id)}><Trash2 className="h-4 w-4" /></button>
              </div>
            </div>
            <button className="flex w-full items-center gap-1 border-t border-slate-100 px-5 py-2 text-xs text-slate-500 hover:text-brand-600 dark:border-white/5" aria-expanded={open === s.id} onClick={() => setOpen(open === s.id ? null : s.id)}>
              <ChevronDown className={`h-4 w-4 transition ${open === s.id ? "rotate-180" : ""}`} /> Delivery history</button>
            {open === s.id && <History id={s.id} />}
          </Card>))}</div>)}
      {form && <ScheduleForm key={form.item?.id ?? "new"} initial={form.item} onClose={() => setForm(null)} />}
    </>
  );
}
