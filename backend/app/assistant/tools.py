"""The AI Pilot's tools: the only things it can do. Every tool is

* an allowlisted name with a validated argument schema (a model or a user can't invent a new action),
* scoped to the signed-in user (every query filters on the owner),
* either `read` (runs immediately) or `confirm` (only ever creates a pending action; the SERVER runs it after the user says yes)."""
from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.agents.graph import run_workflow
from backend.app.analytics.executive import run_executive_summary
from backend.app.analytics.question import resolve_followup
from backend.app.analytics.rca import Budget, run_rca
from backend.app.analytics.roles import detect_roles
from backend.app.analytics.utils import jsonable
from backend.app.assistant import knowledge
from backend.app.core.exceptions import AppError
from backend.app.models import Analysis, Dataset, Report, User
from backend.app.services import analysis as an_svc
from backend.app.services import datasets as ds_svc
from backend.app.services import entitlements as ent
from backend.app.services import reports as rep_svc


class ToolError(Exception):
    """A problem the user can act on (shown to them as the reply)."""


@dataclass
class Ctx:
    db: Session
    user: User
    page: str | None = None                 # the screen the user is on (context only, never trusted for access)
    dataset_id: int | None = None           # the data source this chat is about
    prev_question: str | None = None        # the last data question in this chat, for follow-ups ("what about South?")
    prev_dataset_ids: list[int] = field(default_factory=list)
    last_analysis_id: int | None = None


@dataclass
class ToolResult:
    text: str
    data: dict = field(default_factory=dict)
    ui: list[dict] = field(default_factory=list)        # things the browser should do: navigate, change theme, download
    links: list[dict] = field(default_factory=list)     # [{"label", "to"}]
    charts: list[dict] = field(default_factory=list)


@dataclass
class Tool:
    name: str
    description: str
    params: type[BaseModel]
    risk: Literal["read", "confirm"]
    run: Callable[[Ctx, Any], ToolResult]
    summary: Callable[[Ctx, Any], str] | None = None     # confirm tools: what will happen, in one sentence


TOOLS: dict[str, Tool] = {}


def tool(name: str, description: str, params: type[BaseModel], risk: str = "read", summary: Callable | None = None):
    def deco(fn: Callable) -> Callable:
        TOOLS[name] = Tool(name, description, params, risk, fn, summary)  # type: ignore[arg-type]
        return fn
    return deco


class NoArgs(BaseModel):
    pass


# --------------------------------------------------------------------------------------------- data source lookup
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def resolve_dataset(ctx: Ctx, ref: str | None, kind: str | None = "table") -> Dataset:
    rows = list(ctx.db.scalars(select(Dataset).where(Dataset.owner_id == ctx.user.id).order_by(Dataset.created_at.desc(), Dataset.id.desc())))
    if kind:
        rows = [d for d in rows if d.kind == kind]
    if not rows:
        raise ToolError("You have no data sources yet. Upload one on the Data sources page (or load the demo dataset) and ask me again.")
    ref = (ref or "").strip().strip("“”\"'")
    if not ref:
        return next((d for d in rows if d.id == ctx.dataset_id), rows[0])
    if ref.isdigit() and (hit := next((d for d in rows if d.id == int(ref)), None)):
        return hit
    n = _norm(ref)
    keys = {d.id: {_norm(d.name), _norm(d.original_filename), _norm(d.table_name)} - {""} for d in rows}
    for d in rows:
        if n in keys[d.id]:
            return d
    part = [d for d in rows if any(n in k or k in n for k in keys[d.id] if len(k) >= 3)]
    if len(part) == 1:
        return part[0]
    close = difflib.get_close_matches(n, [k for d in rows for k in keys[d.id]], n=1, cutoff=0.6)
    if close and (hit := next((d for d in rows if close[0] in keys[d.id]), None)):
        return hit
    names = ", ".join(f"“{d.name}”" for d in rows[:6])
    raise ToolError(f"I couldn't find a data source called “{ref}”. You have: {names}.")


def _limit(db: Session, user: User, feature: str | None = None, limit: str | None = None) -> None:
    try:
        if feature:
            ent.check_feature(db, user, feature)
        if limit:
            ent.check_limit(db, user, limit)
    except AppError as e:
        raise ToolError(str(e)) from e


# --------------------------------------------------------------------------------------------- navigation and theme
PAGES = [("/", ("overview", "dashboard", "home", "main page", "start page")), ("/datasets", ("data sources", "data source", "datasets", "dataset", "my data", "data", "upload", "files")),
         ("/workspace", ("analysis workspace", "workspace")), ("/advanced", ("advanced analytics", "advanced", "regression", "hypothesis", "pivot", "pareto", "variance", "statistics")),
         ("/intelligence?tab=executive", ("executive summary", "executive", "management summary")), ("/intelligence?tab=root", ("root cause", "root cause analysis", "why did")),
         ("/intelligence?tab=scenario", ("scenarios", "scenario", "what if", "simulation")), ("/intelligence?tab=insights", ("insight discovery", "insights", "discovery")),
         ("/intelligence", ("ai intelligence", "intelligence")), ("/geo-revenue", ("global revenue intelligence", "global revenue map", "global revenue", "geo revenue", "revenue map", "map", "geo")),
         ("/chat", ("ask your data", "ask data", "chat page", "chat")), ("/sql", ("sql editor", "sql", "query editor", "queries")),
         ("/reports", ("reports", "report", "my reports", "downloads")), ("/history", ("history", "past analyses", "analyses")),
         ("/billing", ("plan and billing", "plan & billing", "billing", "plans", "pricing", "subscription", "usage")), ("/settings", ("settings", "preferences", "profile", "account", "my account")),
         ("/admin/overview", ("super admin", "admin", "admin panel"))]


PAGE_LABELS = {"/": "the overview", "/datasets": "Data sources", "/workspace": "the analysis workspace", "/advanced": "Advanced analytics", "/intelligence": "AI intelligence",
               "/intelligence?tab=executive": "the executive summary", "/intelligence?tab=root": "root cause analysis", "/intelligence?tab=scenario": "scenarios", "/intelligence?tab=insights": "insight discovery",
               "/geo-revenue": "Global Revenue Intelligence", "/chat": "Ask your data", "/sql": "the SQL editor", "/reports": "Reports", "/history": "History", "/billing": "Plan & billing",
               "/settings": "Settings", "/admin/overview": "the admin area"}


class NavigateArgs(BaseModel):
    page: str = Field(min_length=1, max_length=80, description="Where to go, e.g. 'sql editor', 'reports', 'executive summary'.")


def is_page_name(text: str) -> bool:
    """True when `text` is exactly the name of a page ("global revenue map"), as opposed to a phrase that merely contains one."""
    n = _norm(text).replace(" and ", " ")
    return any(n == _norm(nm).replace(" and ", " ") for _, names in PAGES for nm in names)


def resolve_page(text: str) -> str | None:
    n = _norm(text).replace(" and ", " ")
    best, score = None, 0
    for path, names in PAGES:
        for nm in names:
            k = _norm(nm).replace(" and ", " ")
            if n == k:
                return path
            if (k in n or n in k) and len(k) > score and len(n) >= 3:
                best, score = path, len(k)
    return best


@tool("navigate", "Open a page of the app.", NavigateArgs)
def _navigate(ctx: Ctx, a: NavigateArgs) -> ToolResult:
    path = resolve_page(a.page)
    if not path:
        raise ToolError(f"I don't know a page called “{a.page}”. I can open: overview, data sources, analysis workspace, advanced analytics, AI intelligence, global revenue map, ask your data, SQL editor, reports, history, billing and settings.")
    if path.startswith("/admin") and ctx.user.role != "super_admin":
        raise ToolError("The admin area is only available to super admins.")
    return ToolResult(f"Opening {PAGE_LABELS.get(path, 'that page')}.", ui=[{"type": "navigate", "to": path}])


class ThemeArgs(BaseModel):
    theme: Literal["light", "dark", "system"]


@tool("set_theme", "Switch the app theme (light, dark or system).", ThemeArgs)
def _theme(ctx: Ctx, a: ThemeArgs) -> ToolResult:
    word = {"light": "Light (warm cream)", "dark": "Dark (warm charcoal)", "system": "System"}[a.theme]
    return ToolResult(f"Switched to the {word} theme.", ui=[{"type": "theme", "value": a.theme}])


# --------------------------------------------------------------------------------------------- reading the user's data sources
@tool("list_datasets", "List the user's data sources.", NoArgs)
def _list(ctx: Ctx, a: NoArgs) -> ToolResult:
    rows = list(ctx.db.scalars(select(Dataset).where(Dataset.owner_id == ctx.user.id).order_by(Dataset.created_at.desc(), Dataset.id.desc())))
    if not rows:
        return ToolResult("You don't have any data sources yet. Upload a file or load the demo dataset on the Data sources page.", links=[{"label": "Open Data sources", "to": "/datasets"}])
    parts = [f"“{d.name}” ({d.kind}" + (f", {d.row_count:,} rows × {d.column_count} columns" if d.kind == "table" else "") + ")" for d in rows[:8]]
    more = f", and {len(rows) - 8} more" if len(rows) > 8 else ""
    return ToolResult(f"You have {len(rows)} data source{'s' if len(rows) != 1 else ''}: " + "; ".join(parts) + more + ".", data={"datasets": [ds_svc.serialize(d) for d in rows[:20]]},
                      links=[{"label": "Open Data sources", "to": "/datasets"}])


class DatasetArgs(BaseModel):
    dataset: str | None = Field(default=None, max_length=200, description="Name or id of the data source; empty means the one this chat is about.")


@tool("describe_dataset", "Describe one data source: size, columns, key measures, dates and quality.", DatasetArgs)
def _describe(ctx: Ctx, a: DatasetArgs) -> ToolResult:
    ds = resolve_dataset(ctx, a.dataset, kind=None)
    if ds.kind == "document":
        return ToolResult(f"“{ds.name}” is a text document ({ds.size_bytes:,} bytes). You can ask questions about it and I will answer with cited passages.", links=[{"label": "Open it", "to": f"/datasets/{ds.id}"}])
    df = ds_svc.load_df(ds)
    roles = detect_roles(df)
    bits = [f"“{ds.name}” has {ds.row_count:,} rows and {ds.column_count} columns."]
    key = [f"{k} = {roles[k]}" for k in ("revenue", "cost", "quantity") if roles.get(k)]
    if key:
        bits.append("Key measures I recognise: " + ", ".join(key) + ".")
    if roles.get("date"):
        d = df[roles["date"]].dropna()
        if len(d):
            bits.append(f"Dates in “{roles['date']}” run from {d.min():%Y-%m-%d} to {d.max():%Y-%m-%d}.")
    if roles.get("dimensions"):
        bits.append("You can break results down by " + ", ".join(roles["dimensions"][:5]) + ".")
    q = ds.quality or {}
    if q.get("score") is not None:
        bits.append(f"Data quality is {q['score']}/100" + (f" ({q['grade']})" if q.get("grade") else "") + ".")
    return ToolResult(" ".join(bits), data={"dataset": ds_svc.serialize(ds)}, links=[{"label": "Open the data source", "to": f"/datasets/{ds.id}"}])


@tool("data_quality", "Report the data-quality score and the most important issues of a data source.", DatasetArgs)
def _quality(ctx: Ctx, a: DatasetArgs) -> ToolResult:
    ds = resolve_dataset(ctx, a.dataset, kind=None)
    q = ds.quality or {}
    if q.get("score") is None:
        return ToolResult(f"There is no quality report for “{ds.name}” yet.")
    issues = (q.get("issues") or [])[:4]
    text = f"“{ds.name}” scores {q['score']}/100" + (f" ({q['grade']})" if q.get("grade") else "") + "."
    if issues:
        text += " Main issues: " + "; ".join(f"{i.get('message', i.get('type', ''))}" + (f" in “{i['column']}”" if i.get("column") else "") for i in issues) + "."
    else:
        text += " No issues were found."
    return ToolResult(text, data={"quality": jsonable(q)}, links=[{"label": "Open the data source", "to": f"/datasets/{ds.id}"}])


# --------------------------------------------------------------------------------------------- analysis
class AskArgs(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    dataset: str | None = Field(default=None, max_length=200)


@tool("ask_data", "Answer a question about a data source with verified numbers.", AskArgs)
def _ask(ctx: Ctx, a: AskArgs) -> ToolResult:
    ds = resolve_dataset(ctx, a.dataset)
    _limit(ctx.db, ctx.user, "ai_chat", "chat_messages_per_month")
    ids = [ds.id]
    analysis = an_svc.create_analysis(ctx.db, ctx.user, a.question, ids)
    runctx, _ = an_svc.build_context(ctx.db, ctx.user, a.question, ids)
    follow = {"question": a.question, "followup": False, "note": None}
    if ctx.prev_question and ctx.prev_dataset_ids == ids and runctx.primary:
        try:   # "what about South?" is rewritten into a complete question using the previous one
            follow = resolve_followup(a.question, runctx.tables[runctx.primary], ctx.prev_question)
        except Exception:
            pass
    runctx.question = follow["question"]
    state = run_workflow(runctx)
    analysis.trace = jsonable(state["trace"])
    analysis.result = jsonable({"dataset_ids": ids, "plan": state.get("plan"), "answer": state.get("answer"), "report": state.get("report"), "validation": state.get("validation")})
    analysis.status = state["status"]
    analysis.error = "; ".join(state.get("errors", []))
    analysis.finished_at = datetime.now(UTC)
    ctx.db.commit()
    rep = state.get("report") or {}
    ctx.last_analysis_id = analysis.id
    charts = []
    if ent.feature_state(ctx.db, ctx.user)["data_visualization"]:
        allc, cols = rep.get("charts") or [], set(rep.get("result_columns") or [])
        # only charts built from the columns of this answer support it; generic profile charts about other columns do not
        charts = [c for c in allc if not cols or c.get("x") in cols][:2] or allc[:1]
    text = state.get("answer") or "I couldn't produce an answer for that."
    if follow["followup"] and follow.get("note"):
        text = f"{follow['note']}\n{text}"
    return ToolResult(text, data=jsonable({"analysis_id": analysis.id, "resolved_question": follow["question"], "dataset_ids": ids, "sql": rep.get("sql"),
                                          "result_columns": rep.get("result_columns"), "result_rows": (rep.get("result_rows") or [])[:10],
                                          "clarification": rep.get("clarification"), "recommendations": (rep.get("recommendations") or [])[:3]}),
                      charts=jsonable(charts), links=[{"label": "Open the full analysis", "to": f"/history/{analysis.id}"}])


class InvestigateArgs(BaseModel):
    dataset: str | None = Field(default=None, max_length=200)
    metric: str | None = Field(default=None, max_length=80, description="Optional KPI to focus on, e.g. 'revenue' or 'profit'.")


@tool("investigate", "Autonomously find which KPIs changed unusually, test explanations, and report evidence with confidence.", InvestigateArgs)
def _investigate(ctx: Ctx, a: InvestigateArgs) -> ToolResult:
    ds = resolve_dataset(ctx, a.dataset)
    _limit(ctx.db, ctx.user, "ai_agents")
    res = run_rca(ds_svc.load_df(ds), ds.table_name, ds.name, "standard", metric=None, budget=Budget(max_seconds=15.0))
    if res["status"] != "ok":
        raise ToolError(res["message"])
    lines = [res["headline"]]
    for w in res.get("warnings", [])[:1]:
        lines.append(w)
    for inv in res["investigations"][:2]:
        lines.append(inv["summary"])
        top = [r for r in inv["recommendations"][:2]]
        if top:
            lines.append("Next steps: " + " ".join(f"({i + 1}) {r['text']}" for i, r in enumerate(top)))
    lines.append("These are contributing factors found in your data, not proven causes.")
    charts = []
    for inv in res["investigations"][:1]:
        wf = next(iter(inv["charts"]["waterfalls"].values()), None)
        if wf:
            charts.append({"type": "bar", "title": wf["title"], "x": "label", "y": ["variance"], "signed": True, "data": [{"label": r["label"], "variance": r["value"]} for r in wf["data"] if r["kind"] == "delta"]})
    return ToolResult("\n".join(lines), data=jsonable({"notable": res["scan"]["notable"], "kpis_scanned": len(res["scan"]["changes"]), "verified": res.get("verified_all"), "budget": res["budget"]["used"]}),
                      charts=charts, links=[{"label": "Open AI intelligence", "to": "/intelligence?tab=root"}])


@tool("executive_summary", "Give the management summary of a data source.", DatasetArgs)
def _exec(ctx: Ctx, a: DatasetArgs) -> ToolResult:
    ds = resolve_dataset(ctx, a.dataset)
    _limit(ctx.db, ctx.user, "ai_agents")
    try:
        res = run_executive_summary(ds_svc.load_df(ds), ds.table_name, ds.name, "standard", (ds.quality or {}).get("score"))
    except AppError as e:
        raise ToolError(str(e)) from e
    lines = [s["text"] for s in res["performance"][:3]]
    lines += [("Risk: " if i in res["risks"] else "Opportunity: ") + i["text"] for i in (res["risks"][:1] + res["opportunities"][:1])]
    return ToolResult("\n".join(lines) or "There is not enough data for an executive summary.", links=[{"label": "Open the executive summary", "to": "/intelligence?tab=executive"}])


@tool("list_reports", "List the user's recent reports.", NoArgs)
def _reports(ctx: Ctx, a: NoArgs) -> ToolResult:
    rows = list(ctx.db.scalars(select(Report).where(Report.owner_id == ctx.user.id).order_by(Report.id.desc()).limit(5)))
    if not rows:
        return ToolResult("You haven't created any reports yet. Open an analysis or the executive summary and choose PDF or Excel.", links=[{"label": "Open Reports", "to": "/reports"}])
    return ToolResult(f"Your {len(rows)} most recent report{'s' if len(rows) != 1 else ''}: " + "; ".join(f"“{r.title}” ({r.format.upper()}, {r.created_at:%d %b})" for r in rows) + ".",
                      data={"reports": [{"id": r.id, "title": r.title, "format": r.format} for r in rows]}, links=[{"label": "Open Reports", "to": "/reports"}])


class MakeReportArgs(BaseModel):
    format: Literal["pdf", "xlsx"] = "pdf"


@tool("make_report", "Create a PDF or Excel report from the latest analysis in this chat.", MakeReportArgs)
def _make_report(ctx: Ctx, a: MakeReportArgs) -> ToolResult:
    aid = ctx.last_analysis_id
    an = ctx.db.get(Analysis, aid) if aid else ctx.db.scalar(select(Analysis).where(Analysis.owner_id == ctx.user.id, Analysis.status == "completed").order_by(Analysis.id.desc()))
    if not an or an.owner_id != ctx.user.id:
        raise ToolError("There is no finished analysis to turn into a report yet. Ask me a question about your data first.")
    try:
        rec = rep_svc.create_report(ctx.db, ctx.user, an, a.format, None)
    except AppError as e:
        raise ToolError(str(e)) from e
    return ToolResult(f"Created the {a.format.upper()} report “{rec.title}”.", data={"report_id": rec.id}, ui=[{"type": "download", "report_id": rec.id, "format": rec.format, "title": rec.title}],
                      links=[{"label": "Open Reports", "to": "/reports"}])


class HelpArgs(BaseModel):
    topic: str = Field(default="capabilities", max_length=80)


@tool("app_help", "Explain a feature of DataPilot AI (upload, reports, SQL editor, themes, security, limits).", HelpArgs)
def _app_help(ctx: Ctx, a: HelpArgs) -> ToolResult:
    hit = knowledge.find(a.topic)
    return ToolResult(hit[1] if hit else knowledge.TOPICS["capabilities"][1])


# --------------------------------------------------------------------------------------------- changes: need the user's confirmation
@tool("delete_dataset", "Delete a data source (needs confirmation).", DatasetArgs, risk="confirm",
      summary=lambda ctx, a: (lambda d: f"Delete the data source “{d.name}” ({d.row_count:,} rows)? This cannot be undone.")(resolve_dataset(ctx, a.dataset, kind=None)))
def _delete(ctx: Ctx, a: DatasetArgs) -> ToolResult:
    ds = resolve_dataset(ctx, a.dataset, kind=None)
    name = ds.name
    ds_svc.delete(ctx.db, ctx.user, ds)
    return ToolResult(f"Deleted “{name}”.", ui=[{"type": "refresh", "what": "datasets"}])


# --------------------------------------------------------------------------------------------- execution
def validate(name: str, args: dict | None) -> tuple[Tool, BaseModel]:
    t = TOOLS.get(name)
    if t is None:
        raise ToolError("That isn't something I can do.")
    try:
        return t, t.params(**(args or {}))
    except ValidationError as e:
        raise ToolError("I couldn't understand the details of that request: " + "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:2])) from e


def run_tool(ctx: Ctx, name: str, args: dict | None) -> ToolResult:
    t, parsed = validate(name, args)
    try:
        return t.run(ctx, parsed)
    except ToolError:
        raise
    except AppError as e:
        raise ToolError(str(e)) from e
