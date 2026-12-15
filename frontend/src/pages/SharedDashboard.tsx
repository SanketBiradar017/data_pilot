import { useMutation, useQuery } from "@tanstack/react-query";
import { Download, Filter as FilterIcon, Lock, X } from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import FilterField from "../components/dashboard/FilterField";
import { WidgetBody, WidgetFrame } from "../components/dashboard/WidgetView";
import { ThemeToggle } from "../components/ThemeToggle";
import { ErrorNote, Loading, Spinner } from "../components/ui";
import { useAuth } from "../lib/auth";
import { activeFilters, drillInto, toggleFilter, viewerFilters, type DashFilter, type FilterOptions, type SharedLocked, type SharedView, type Widget, type WidgetResult } from "../lib/dashboards";
import { NEXT_KEY, sharedFetch, sharedJson, viewerStore } from "../lib/shared";
import { usePlatform } from "../lib/platform";

const ROW = 88, GAP = 12;

function Shell({ children, title }: { children: React.ReactNode; title?: string }) {
  const p = usePlatform() as { app_name?: string } | undefined;
  return (
    <div className="min-h-full bg-slate-50 dark:bg-ink-950">
      <header className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-3 sm:px-8 dark:border-white/10 dark:bg-ink-900">
        <span className="truncate font-semibold">{title ?? p?.app_name ?? "DataPilot AI"}</span><ThemeToggle />
      </header>
      <main className="w-full px-4 py-6 sm:px-8">{children}</main>
    </div>
  );
}

function Locked({ token, requires, onUnlocked }: { token: string; requires: "login" | "password"; onUnlocked: () => void }) {
  const nav = useNavigate();
  const { user } = useAuth();
  const [pw, setPw] = useState("");
  const unlock = useMutation({
    mutationFn: () => sharedJson<{ access_token: string }>(token, "/unlock", { password: pw }),
    onSuccess: (r) => { viewerStore.set(token, r.access_token); onUnlocked(); },
  });
  const submit = (e: FormEvent) => { e.preventDefault(); unlock.mutate(); };
  if (requires === "login") return (
    <div className="card mx-auto mt-16 max-w-md p-6 text-center">
      <Lock className="mx-auto mb-3 h-7 w-7 text-brand-600" />
      <h1 className="text-lg font-semibold">This dashboard is private</h1>
      <p className="mt-2 text-sm text-slate-500">{user ? `You are signed in as ${user.email}, which has not been invited. Ask the owner to invite this address, or sign in with another account.` : "Sign in with the DataPilot account that was invited to view it."}</p>
      <button className="btn-primary mt-4" onClick={() => { try { sessionStorage.setItem(NEXT_KEY, `/s/${token}`); } catch { /* ignore */ } if (user) { localStorage.removeItem("datapilot.token"); window.location.assign("/login"); } else nav("/login"); }}>{user ? "Sign in with a different account" : "Sign in"}</button>
    </div>);
  return (
    <form onSubmit={submit} className="card mx-auto mt-16 max-w-md p-6">
      <Lock className="mx-auto mb-3 h-7 w-7 text-brand-600" />
      <h1 className="text-center text-lg font-semibold">Enter the password</h1>
      <label className="label mt-4" htmlFor="sh-pass">Password</label>
      <input id="sh-pass" type="password" autoFocus autoComplete="current-password" className="input" value={pw} onChange={(e) => setPw(e.target.value)} />
      <div className="mt-3"><ErrorNote error={unlock.error} /></div>
      <button className="btn-primary mt-4 w-full justify-center" disabled={!pw || unlock.isPending}>{unlock.isPending && <Spinner />} View dashboard</button>
    </form>);
}

function Viewer({ token, view }: { token: string; view: SharedView }) {
  const perms = view.permissions;
  const [filters, setFilters] = useState<DashFilter[]>([]);
  const [drill, setDrill] = useState<Record<string, string[]>>({});
  const [narrow, setNarrow] = useState(() => window.innerWidth < 768);
  useEffect(() => { const f = () => setNarrow(window.innerWidth < 768); window.addEventListener("resize", f); return () => window.removeEventListener("resize", f); }, []);
  const sent = useMemo(() => viewerFilters(perms, activeFilters(filters)), [perms, filters]);
  const data = useQuery({ queryKey: ["shared-data", token, sent, drill], placeholderData: (p) => p, retry: false,
    queryFn: () => sharedJson<{ widgets: Record<string, WidgetResult> }>(token, "/data", { filters: sent, drill: perms.can_drill ? drill : {} }) });
  const pdf = useMutation({
    mutationFn: async () => {
      const res = await sharedFetch(token, "/export.pdf", { filters: sent, drill: perms.can_drill ? drill : {} });
      const url = URL.createObjectURL(await res.blob());
      const a = Object.assign(document.createElement("a"), { href: url, download: `${view.name}.pdf` }); document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
    } });
  const results = data.data?.widgets ?? {};
  const pick = (w: Widget) => (label: string) => {
    const r = results[String(w.id)];
    if (r?.kind !== "chart") return;
    if (r.drill.can_drill && perms.can_drill) { setDrill((s) => ({ ...s, [w.id]: drillInto(s[w.id] ?? [], label) })); return; }
    if (perms.can_filter) setFilters((f) => toggleFilter(f, { column: r.drill.dimension, op: "eq", value: label, source: w.id }));
  };
  const chips = filters.filter((f) => f.source);
  const sorted = [...view.widgets].sort((a, b) => a.y - b.y || a.x - b.x);
  const clickable = perms.can_filter || perms.can_drill;
  return (
    <>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div><h1 className="text-2xl font-semibold tracking-tight">{view.name}</h1>{view.description && <p className="mt-1 text-sm text-slate-500">{view.description}</p>}</div>
        {perms.can_export_pdf && <button className="btn-ghost" onClick={() => pdf.mutate()} disabled={pdf.isPending}>{pdf.isPending ? <Spinner /> : <Download className="h-4 w-4" />} PDF</button>}
      </div>
      <div className="mb-3"><ErrorNote error={pdf.error ?? data.error} /></div>
      {perms.can_filter && (view.filters.length > 0 || chips.length > 0) && (
        <div className="card mb-4 p-3">
          <div className="flex flex-wrap items-end gap-3"><FilterIcon className="mb-2 h-4 w-4 text-slate-400" aria-hidden />
            {view.filters.map((c) => <FilterField key={c.column + c.dataset_id} cacheKey={["shared-opts", token]} c={c}
              load={() => sharedJson<FilterOptions>(token, `/filter-options?dataset_id=${c.dataset_id}&column=${encodeURIComponent(c.column)}`)} value={filters.find((f) => f.column === c.column && !f.source)}
              onChange={(f) => setFilters((fs) => [...fs.filter((x) => x.column !== c.column || x.source), ...(f ? [f] : [])])} />)}
            {(sent.length > 0 || Object.keys(drill).length > 0) && <button className="mb-1.5 text-xs text-brand-700 underline dark:text-brand-400" onClick={() => { setFilters([]); setDrill({}); }}>Reset all</button>}</div>
          {chips.length > 0 && <div className="mt-2 flex flex-wrap gap-2">{chips.map((f) => (
            <span key={f.column} className="inline-flex items-center gap-1 rounded-full bg-brand-50 px-2.5 py-1 text-xs font-medium text-brand-800 dark:bg-brand-500/15 dark:text-brand-100">{f.column} = {String(f.value)}
              <button aria-label={`Clear filter ${f.column}`} onClick={() => setFilters((fs) => fs.filter((x) => x !== f))}><X className="h-3 w-3" /></button></span>))}</div>}
        </div>)}
      <div className={narrow ? "space-y-3" : "grid"} style={narrow ? undefined : { gridTemplateColumns: "repeat(12, minmax(0, 1fr))", gridAutoRows: ROW, gap: GAP }}>
        {sorted.map((w) => (
          <div key={w.id} style={narrow ? { height: Math.max(w.h, 3) * ROW } : { gridColumn: `${w.x + 1} / span ${w.w}`, gridRow: `${w.y + 1} / span ${w.h}` }} className="min-w-0">
            <WidgetFrame widget={w} editing={false} onEdit={() => {}} onDelete={() => {}} dragProps={{}} onResizeDown={() => {}}>
              <WidgetBody result={results[String(w.id)]} loading={data.isFetching} onPick={clickable ? pick(w) : undefined} onDrillBack={(v) => setDrill((s) => ({ ...s, [w.id]: v }))} />
            </WidgetFrame>
          </div>))}
      </div>
    </>
  );
}

export default function SharedDashboard() {
  const token = useParams().token ?? "";
  const { user } = useAuth();
  const q = useQuery({ queryKey: ["shared", token, user?.id ?? 0], retry: false, queryFn: () => sharedJson<SharedView | SharedLocked>(token, "") });
  if (q.isLoading) return <Shell><Loading /></Shell>;
  if (q.error || !q.data) return <Shell><div className="card mx-auto mt-16 max-w-md p-6 text-center"><h1 className="text-lg font-semibold">This link is not available</h1><p className="mt-2 text-sm text-slate-500">It may have expired, been turned off by its owner, or been mistyped.</p></div></Shell>;
  if (q.data.status === "locked") return <Shell><Locked token={token} requires={q.data.requires} onUnlocked={() => q.refetch()} /></Shell>;
  return <Shell title={q.data.name}><Viewer token={token} view={q.data} /></Shell>;
}
