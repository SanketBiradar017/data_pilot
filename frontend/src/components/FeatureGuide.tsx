import { ArrowRight, ChevronLeft, ChevronRight, Check, X, type LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

type Scene =
  | { kind: "type"; text: string }
  | { kind: "rows"; items: string[] }
  | { kind: "bars"; items: string[] }
  | { kind: "progress"; label: string; done: string }
  | { kind: "tiles"; items: [string, string][] };
type Step = { title: string; text: string; scene: Scene };

const type = (text: string): Scene => ({ kind: "type", text });
const rows = (...items: string[]): Scene => ({ kind: "rows", items });
const bars = (...items: string[]): Scene => ({ kind: "bars", items });
const progress = (label: string, done: string): Scene => ({ kind: "progress", label, done });
const tiles = (...items: [string, string][]): Scene => ({ kind: "tiles", items });

/** Short, illustrative walkthroughs. Sample text only — no real data is shown. */
export const GUIDES: Record<string, Step[]> = {
  "Ingest anything": [
    { title: "Open Data sources", text: "Pick a file, or choose a SQL database or Google Sheet.", scene: rows("CSV · Excel · JSON", "Parquet · SQLite", "PDF · DOCX · Markdown", "SQL database") },
    { title: "Drop your file", text: "Upload by drag and drop. Parsing and type detection start immediately.", scene: progress("Uploading sales.csv", "Ingested and ready") },
    { title: "Start analysing", text: "The dataset appears in your workspace with a profile already built.", scene: tiles(["Rows", "ready"], ["Columns", "typed"], ["Quality", "scored"]) },
  ],
  "Auto profiling": [
    { title: "Data lands", text: "Profiling runs automatically on every new dataset.", scene: progress("Profiling columns", "Profile complete") },
    { title: "Read each column", text: "Types, missing values, distributions and top values per column.", scene: bars("Numeric", "Text", "Dates", "Missing") },
    { title: "Check the quality score", text: "A 0–100 score points to what needs cleaning first.", scene: tiles(["Quality", "0–100"], ["Issues", "ranked"]) },
  ],
  "One-click cleaning": [
    { title: "Open the Clean tab", text: "Issues are listed with how many rows each affects.", scene: rows("Duplicate rows", "Missing values", "Outliers", "Whitespace and casing") },
    { title: "Choose fixes", text: "Select what to apply, then run it in one click.", scene: progress("Applying selected fixes", "Cleaned") },
    { title: "Review the log", text: "Every change is logged, so nothing happens silently.", scene: rows("Removed duplicates", "Filled missing values", "Trimmed whitespace") },
  ],
  "Automated EDA": [
    { title: "Open Analysis workspace", text: "Pick a dataset and run the analysis.", scene: progress("Analysing dataset", "Analysis complete") },
    { title: "Get ranked findings", text: "Trends, correlations and anomalies, ordered by relevance.", scene: rows("Trend with projection", "Strong correlation", "Anomaly detected", "Significant difference") },
    { title: "Drill into evidence", text: "Each finding links to the chart and numbers behind it.", scene: bars("Jan", "Feb", "Mar", "Apr", "May") },
  ],
  "Ask in plain English": [
    { title: "Ask a question", text: "Type it the way you would ask a colleague.", scene: type("Top 5 categories by revenue") },
    { title: "SQL is written for you", text: "A read-only query is generated and validated before it runs.", scene: rows("SELECT category, SUM(revenue)", "FROM sales GROUP BY 1", "ORDER BY 2 DESC LIMIT 5") },
    { title: "Get a verified answer", text: "You get a chart and an answer re-checked against raw data.", scene: bars("A", "B", "C", "D", "E") },
  ],
  "SQL editor": [
    { title: "Open SQL editor", text: "All your datasets are tables you can query together.", scene: rows("sales", "customers", "products") },
    { title: "Write a query", text: "Join across sources. Only read-only SQL is allowed.", scene: type("SELECT * FROM sales JOIN customers") },
    { title: "Chart or save it", text: "Turn results into a chart or save the query for later.", scene: bars("Q1", "Q2", "Q3", "Q4") },
  ],
  "Multi-agent workflow": [
    { title: "Planner reads your question", text: "It decides which agents are needed.", scene: rows("Planner") },
    { title: "Specialists work in order", text: "Profiler, SQL, analytics and research agents run with live status.", scene: rows("Profiler", "SQL", "Analytics", "Research") },
    { title: "Validation closes the loop", text: "The validation agent checks results before the report is built.", scene: rows("Validation", "Report") },
  ],
  "Evidence-verified": [
    { title: "A claim is made", text: "The analysis states a number, such as a total or an average.", scene: type("Revenue grew 12% in Q3") },
    { title: "It is re-computed", text: "The number is recalculated from raw data a second way.", scene: progress("Re-computing from raw data", "Matches the source") },
    { title: "Unsupported claims drop", text: "If it does not match, it is removed rather than shown.", scene: rows("Verified claims kept", "Unsupported claims dropped") },
  ],
  "Document research": [
    { title: "Upload a PDF or doc", text: "PDF, DOCX and Markdown are indexed for search.", scene: progress("Indexing document", "Ready to question") },
    { title: "Ask about it", text: "Questions are answered from the document text.", scene: type("What does the contract say about renewal?") },
    { title: "See cited passages", text: "Passages are quoted verbatim with their source.", scene: rows("Quoted passage 1", "Quoted passage 2") },
  ],
  "Interactive charts": [
    { title: "Pick a chart", text: "Bar, line, pie, scatter, histogram or correlation heatmap.", scene: rows("Bar", "Line", "Pie", "Scatter", "Histogram") },
    { title: "Explore it", text: "Hover for values and switch columns to compare.", scene: bars("A", "B", "C", "D", "E", "F") },
    { title: "Export", text: "Download the chart data as CSV.", scene: progress("Exporting CSV", "Downloaded") },
  ],
  "Transparent trace": [
    { title: "Open the trace", text: "Every answer keeps a record of how it was produced.", scene: rows("Planner", "SQL", "Analytics", "Validation") },
    { title: "See timing", text: "Each agent shows how long it took.", scene: bars("Planner", "SQL", "Analytics", "Validation") },
    { title: "Inspect evidence", text: "Open the evidence each agent produced.", scene: rows("Query", "Result rows", "Check") },
  ],
  "Direct database connections": [
    { title: "Open Databases", text: "Choose PostgreSQL, MySQL, SQL Server or SQLite.", scene: rows("PostgreSQL", "MySQL", "SQL Server", "SQLite") },
    { title: "Connect and test", text: "Use a URL or host and credentials. The connection is tested before saving, and the password is encrypted.", scene: progress("Testing connection", "Connected · read-only") },
    { title: "Browse the schema", text: "Tables, columns and relationships are discovered for you.", scene: rows("customers", "orders → customers", "products") },
    { title: "Import and analyse", text: "Import tables, then analyse, ask questions or auto-create a dashboard.", scene: tiles(["Analyse", "go"], ["Ask", "go"], ["Dashboard", "go"]) },
  ],
  "Google Sheets & auto-refresh": [
    { title: "Link a source", text: "Connect Google Sheets, or import a database table.", scene: rows("Google Sheet", "Database table") },
    { title: "Choose a schedule", text: "Refresh hourly, daily or on your own interval.", scene: rows("Hourly", "Daily", "Weekly") },
    { title: "Stay current", text: "Data refreshes by itself. You are notified if a refresh fails.", scene: progress("Refreshing data", "Up to date") },
  ],
  "Interactive dashboards": [
    { title: "Create a dashboard", text: "Start blank, or auto-generate one from a dataset.", scene: progress("Generating dashboard", "Dashboard ready") },
    { title: "Review KPIs and charts", text: "KPI cards, trends and breakdowns are laid out for you.", scene: tiles(["Records", "KPI"], ["Total", "KPI"], ["Trend", "line"]) },
    { title: "Edit and filter", text: "Rearrange widgets and add filters to explore.", scene: bars("Region A", "Region B", "Region C") },
  ],
  "Secure sharing": [
    { title: "Click Share", text: "Open the share panel on any dashboard.", scene: rows("Share dashboard") },
    { title: "Set protection", text: "Add an optional password and an expiry date.", scene: rows("Password: optional", "Expires: optional") },
    { title: "Send the link, revoke any time", text: "Turn the link off whenever you like.", scene: progress("Link active", "Access revoked") },
  ],
  "Scheduled email reports": [
    { title: "Pick a dashboard or dataset", text: "Choose what the report is built from.", scene: rows("Sales dashboard", "Customers dataset") },
    { title: "Set the schedule", text: "Daily, weekly or monthly, at a time and timezone you choose.", scene: rows("Daily", "Weekly · Monday 08:00", "Monthly") },
    { title: "Reports arrive by email", text: "PDF, Excel or CSV is sent to your recipients automatically.", scene: progress("Sending report", "Delivered") },
  ],
  "PDF & Excel reports": [
    { title: "Open Reports", text: "Pick an analysis or dataset.", scene: rows("Analysis findings", "Dataset profile") },
    { title: "Choose a format", text: "PDF for sharing, Excel for working with the numbers.", scene: rows("PDF", "Excel") },
    { title: "Download", text: "Findings, charts, SQL, citations and recommendations in one file.", scene: progress("Building report", "Report ready") },
  ],
};

function SceneView({ scene }: { scene: Scene }) {
  if (scene.kind === "type") {
    const n = scene.text.length;
    return (
      <div className="rounded-lg border border-white/10 bg-ink-950 p-4">
        <div className="overflow-hidden whitespace-nowrap font-mono text-sm text-brand-300" style={{ width: `${n}ch`, maxWidth: "100%", animation: `gType ${Math.max(1.2, n * 0.05)}s steps(${n}) both` }}>{scene.text}</div>
      </div>
    );
  }
  if (scene.kind === "rows") return (
    <div className="space-y-2">
      {scene.items.map((t, k) => <div key={t} className="g-pop flex items-center gap-2 rounded-lg border border-white/10 bg-ink-950 px-3.5 py-2.5 text-sm text-slate-200" style={{ animationDelay: `${k * 350}ms` }}><span className="h-2 w-2 rounded-full bg-brand-400" />{t}</div>)}
    </div>
  );
  if (scene.kind === "bars") return (
    <div className="flex h-40 items-end gap-3 rounded-lg border border-white/10 bg-ink-950 p-4">
      {scene.items.map((t, k) => <div key={t} className="flex h-full flex-1 flex-col justify-end gap-1.5"><div className="g-bar w-full rounded-t bg-brand-500" style={{ height: `${35 + ((k * 37) % 55)}%`, animationDelay: `${k * 120}ms` }} /><span className="truncate text-center text-[10px] text-slate-500">{t}</span></div>)}
    </div>
  );
  if (scene.kind === "progress") return (
    <div className="rounded-lg border border-white/10 bg-ink-950 p-4">
      <p className="text-sm text-slate-300">{scene.label}</p>
      <div className="mt-3 h-2 overflow-hidden rounded-full bg-white/10"><div className="g-fill h-full rounded-full bg-brand-500" /></div>
      <p className="g-done mt-3 flex items-center gap-2 text-sm text-emerald-300"><Check className="h-4 w-4" />{scene.done}</p>
    </div>
  );
  return (
    <div className="grid grid-cols-3 gap-3">
      {scene.items.map(([a, b], k) => <div key={a} className="g-pop rounded-lg border border-white/10 bg-ink-950 p-3 text-center" style={{ animationDelay: `${k * 250}ms` }}><p className="text-[11px] uppercase tracking-wide text-slate-500">{a}</p><p className="mt-1 text-lg font-semibold text-brand-300">{b}</p></div>)}
    </div>
  );
}

export function FeatureGuide({ title, icon: Icon, text, onClose }: { title: string; icon: LucideIcon; text: string; onClose: () => void }) {
  const steps = GUIDES[title] ?? [{ title: "Get started", text, scene: rows(title) }];
  const [i, setI] = useState(0), [hold, setHold] = useState(false);
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); if (e.key === "ArrowRight") setI((x) => Math.min(steps.length - 1, x + 1)); if (e.key === "ArrowLeft") setI((x) => Math.max(0, x - 1)); };
    window.addEventListener("keydown", key); return () => window.removeEventListener("keydown", key);
  }, [onClose, steps.length]);
  useEffect(() => {
    if (hold) return;
    const t = setTimeout(() => setI((x) => (x + 1) % steps.length), 4500);
    return () => clearTimeout(t);
  }, [i, hold, steps.length]);
  const s = steps[i];
  return (
    <div className="themed fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4" role="dialog" aria-modal="true" aria-label={`How to use: ${title}`} onClick={onClose}>
      <div className="w-full max-w-xl overflow-hidden rounded-2xl border border-white/10 bg-ink-900" onClick={(e) => e.stopPropagation()} onMouseEnter={() => setHold(true)} onMouseLeave={() => setHold(false)}>
        <div className="flex items-center gap-3 border-b border-white/10 px-5 py-4">
          <span className="inline-flex rounded-xl bg-brand-500/15 p-2.5 text-brand-300"><Icon className="h-5 w-5" /></span>
          <div className="min-w-0 flex-1"><p className="text-xs uppercase tracking-widest text-slate-500">How to use</p><h3 className="truncate font-semibold text-white">{title}</h3></div>
          <button onClick={onClose} aria-label="Close" className="rounded-lg p-2 text-slate-400 transition hover:bg-white/5 hover:text-white"><X className="h-5 w-5" /></button>
        </div>
        <div className="p-5">
          <div key={i} className="g-pop" style={{ animationDelay: "0ms" }}>
            <p className="text-xs font-medium text-brand-400">Step {i + 1} of {steps.length}</p>
            <h4 className="mt-1 text-lg font-semibold text-white">{s.title}</h4>
            <p className="mt-1 text-sm text-slate-400">{s.text}</p>
          </div>
          <div key={`s${i}`} className="mt-4" style={{ minHeight: 170 }}><SceneView scene={s.scene} /></div>
        </div>
        <div className="flex items-center justify-between gap-3 border-t border-white/10 px-5 py-3">
          <div className="flex items-center gap-1.5">
            {steps.map((_, k) => <button key={k} onClick={() => setI(k)} aria-label={`Step ${k + 1}`} className={`h-1.5 rounded-full transition-all duration-300 ${k === i ? "w-8 bg-brand-400" : "w-3 bg-white/20 hover:bg-white/40"}`} />)}
          </div>
          <div className="flex items-center gap-2">
            <button onClick={() => setI((x) => Math.max(0, x - 1))} disabled={i === 0} aria-label="Previous step" className="rounded-lg border border-white/25 p-1.5 text-slate-100 transition hover:border-brand-400 hover:text-brand-300 disabled:cursor-not-allowed disabled:opacity-40"><ChevronLeft className="h-5 w-5" /></button>
            <button onClick={() => setI((x) => Math.min(steps.length - 1, x + 1))} disabled={i === steps.length - 1} aria-label="Next step" className="rounded-lg border border-white/25 p-1.5 text-slate-100 transition hover:border-brand-400 hover:text-brand-300 disabled:cursor-not-allowed disabled:opacity-40"><ChevronRight className="h-5 w-5" /></button>
            <Link to="/login?mode=register" className="btn-primary whitespace-nowrap py-1.5">Try it <ArrowRight className="h-4 w-4" /></Link>
          </div>
        </div>
      </div>
    </div>
  );
}
