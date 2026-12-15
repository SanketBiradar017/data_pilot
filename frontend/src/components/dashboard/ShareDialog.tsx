import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Link2, X } from "lucide-react";
import { useState } from "react";
import { api } from "../../api/client";
import { ago } from "../../lib/format";
import { parseEmails, type CreatedShare, type Share } from "../../lib/dashboards";
import { Badge, ErrorNote, Loading, Spinner } from "../ui";

const EXPIRY = [{ v: 0, l: "Never expires" }, { v: 1, l: "1 day" }, { v: 7, l: "7 days" }, { v: 30, l: "30 days" }, { v: 90, l: "90 days" }];

export default function ShareDialog({ dashboardId, onClose }: { dashboardId: number; onClose: () => void }) {
  const qc = useQueryClient();
  const key = ["shares", dashboardId];
  const list = useQuery({ queryKey: key, queryFn: () => api.get<Share[]>(`/dashboards/${dashboardId}/shares`) });
  const [access, setAccess] = useState<"public" | "private">("public");
  const [emails, setEmails] = useState("");
  const [password, setPassword] = useState("");
  const [days, setDays] = useState(7);
  const [label, setLabel] = useState("");
  const [canFilter, setCanFilter] = useState(true);
  const [canDrill, setCanDrill] = useState(true);
  const [canPdf, setCanPdf] = useState(false);
  const [created, setCreated] = useState<CreatedShare | null>(null);
  const [copied, setCopied] = useState(false);
  const parsed = parseEmails(emails);

  const create = useMutation({
    mutationFn: () => api.post<CreatedShare>(`/dashboards/${dashboardId}/shares`, { label, access, allowed_emails: access === "private" ? parsed.ok : [], password: password || null, expires_in_days: days || null, can_filter: canFilter, can_drill: canDrill, can_export_pdf: canPdf }),
    onSuccess: (r) => { setCreated(r); setPassword(""); setLabel(""); qc.invalidateQueries({ queryKey: key }); },
  });
  const revoke = useMutation({ mutationFn: (id: number) => api.del(`/dashboards/${dashboardId}/shares/${id}`), onSuccess: () => qc.invalidateQueries({ queryKey: key }) });
  const copy = async () => { if (!created) return; await navigator.clipboard?.writeText(created.url).catch(() => {}); setCopied(true); setTimeout(() => setCopied(false), 2000); };
  const blocked = create.isPending || (access === "private" && (!parsed.ok.length || parsed.bad.length > 0)) || (!!password && password.length < 6);

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4" role="dialog" aria-modal="true" aria-label="Share dashboard">
      <div className="card my-8 w-full max-w-2xl p-5">
        <div className="mb-4 flex items-center justify-between"><h2 className="text-lg font-semibold">Share dashboard</h2><button onClick={onClose} aria-label="Close" className="rounded p-1 hover:bg-slate-100 dark:hover:bg-white/10"><X className="h-5 w-5" /></button></div>

        {created && (
          <div role="status" className="mb-4 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm dark:border-emerald-500/30 dark:bg-emerald-500/10">
            <p className="font-medium text-emerald-900 dark:text-emerald-200">Link created. Copy it now — for security it will not be shown again.</p>
            <div className="mt-2 flex gap-2"><input readOnly className="input font-mono text-xs" value={created.url} onFocus={(e) => e.currentTarget.select()} aria-label="Share link" />
              <button className="btn-primary shrink-0" onClick={copy}>{copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />} {copied ? "Copied" : "Copy"}</button></div>
          </div>)}

        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
          <div className="grid gap-3 sm:grid-cols-2">
            <div><label className="label" htmlFor="sh-access">Who can open it</label>
              <select id="sh-access" className="input" value={access} onChange={(e) => setAccess(e.target.value as "public" | "private")}>
                <option value="public">Anyone with the link</option><option value="private">Only invited DataPilot users</option></select></div>
            <div><label className="label" htmlFor="sh-exp">Expires</label>
              <select id="sh-exp" className="input" value={days} onChange={(e) => setDays(Number(e.target.value))}>{EXPIRY.map((x) => <option key={x.v} value={x.v}>{x.l}</option>)}</select></div>
          </div>
          {access === "private" && (
            <div><label className="label" htmlFor="sh-emails">Invited email addresses</label>
              <textarea id="sh-emails" className="input" rows={2} value={emails} onChange={(e) => setEmails(e.target.value)} placeholder="ana@company.com, ben@company.com" />
              <p className="mt-1 text-xs text-slate-500">They must sign in to DataPilot with one of these addresses.</p>
              {parsed.bad.length > 0 && <p role="alert" className="mt-1 text-xs text-red-600">Not valid: {parsed.bad.join(", ")}</p>}</div>)}
          <div className="grid gap-3 sm:grid-cols-2">
            <div><label className="label" htmlFor="sh-pw">Password (optional)</label><input id="sh-pw" type="password" autoComplete="new-password" className="input" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="At least 6 characters" /></div>
            <div><label className="label" htmlFor="sh-label">Label (optional)</label><input id="sh-label" className="input" maxLength={80} value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Board meeting" /></div>
          </div>
          <fieldset className="flex flex-wrap gap-x-5 gap-y-2 text-sm"><legend className="label">Viewers can</legend>
            <label className="flex items-center gap-2"><input type="checkbox" checked={canFilter} onChange={(e) => setCanFilter(e.target.checked)} /> Use filters</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={canDrill} onChange={(e) => setCanDrill(e.target.checked)} /> Drill down</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={canPdf} onChange={(e) => setCanPdf(e.target.checked)} /> Download PDF</label></fieldset>
          <p className="text-xs text-slate-500">Viewers always see the widgets exactly as you built them, including any table rows. They can never edit the dashboard or reach your other data.</p>
          <ErrorNote error={create.error} />
          <button className="btn-primary" disabled={blocked}>{create.isPending ? <Spinner /> : <Link2 className="h-4 w-4" />} Create link</button>
        </form>

        <h3 className="mb-2 mt-6 text-sm font-semibold">Links</h3>
        {list.isLoading ? <Loading /> : !list.data?.length ? <p className="text-sm text-slate-500">No links yet.</p> : (
          <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 dark:divide-white/5 dark:border-white/10">{list.data.map((s) => (
            <li key={s.id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm">
              <div className="min-w-0 flex-1"><p className="truncate font-medium">{s.label || `Link …${s.token_hint}`}</p>
                <p className="text-xs text-slate-500">{s.access === "private" ? `Invited: ${s.allowed_emails.length}` : "Anyone with the link"}{s.has_password ? " · password" : ""}{s.expires_at ? ` · expires ${new Date(s.expires_at).toLocaleDateString()}` : ""} · {s.view_count} view{s.view_count === 1 ? "" : "s"}{s.last_viewed_at ? ` · last ${ago(s.last_viewed_at)}` : ""}</p></div>
              <Badge tone={s.status === "active" ? "green" : "slate"}>{s.status}</Badge>
              {s.status !== "revoked" && <button className="btn-ghost py-1 text-red-700 dark:text-red-300" disabled={revoke.isPending} onClick={() => confirm("Revoke this link? Anyone using it loses access immediately.") && revoke.mutate(s.id)}>Revoke</button>}
            </li>))}</ul>)}
        <div className="mt-2"><ErrorNote error={revoke.error} /></div>
      </div>
    </div>
  );
}
