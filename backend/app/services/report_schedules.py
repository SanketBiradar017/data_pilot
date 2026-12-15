"""Scheduled report emails: when to run (time zones), what to attach (PDF / Excel / CSV), delivery with per-recipient results, retries, history.

Sources: a dashboard (its widgets with current data) or a dataset (summary + rows). Everything is computed with the owner's own data at send time."""
from __future__ import annotations

import io
import logging
import re
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
from reportlab.platypus import Paragraph, Spacer
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.core.exceptions import AppError
from backend.app.models import Dashboard, DashboardWidget, Dataset, Notification, ReportDelivery, ReportSchedule, User
from backend.app.services import appconfig, mailer
from backend.app.services import dashboards as dash_svc
from backend.app.services import report_pdf as rp
from backend.app.services.business_report import Fmt

log = logging.getLogger("datapilot.report_schedules")
FREQUENCIES = ("daily", "weekly", "monthly")
FORMATS = ("pdf", "xlsx", "csv")
MIME = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "csv": "text/csv"}
MAX_RECIPIENTS, MAX_SCHEDULES, MAX_ATTACH_BYTES, MAX_ROWS = 20, 50, 20 * 1024 * 1024, 200_000
RETRY_DELAYS = [timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2)]
CLAIM_TIMEOUT = timedelta(minutes=20)
KEEP_DELIVERIES = 100
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)


# ---------------------------------------------------------------- schedule maths
def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise AppError(f"Unknown time zone '{name[:40]}'. Use a name like Europe/London or Asia/Kolkata.", 422) from None


def parse_time(t: str) -> tuple[int, int]:
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", t or "")
    if not m:
        raise AppError("Time must be HH:MM (24-hour)", 422)
    return int(m[1]), int(m[2])


def next_run(freq: str, time_of_day: str, weekday: int, day_of_month: int, tz: str, after: datetime) -> datetime:
    """The first scheduled moment strictly after `after`, as UTC. Wall-clock time in the schedule's own zone, so 08:00 stays 08:00 across daylight saving."""
    z, (hh, mm) = zone(tz), parse_time(time_of_day)
    local = after.astimezone(z)
    day = local.date()
    for _ in range(0, 70):
        ok = freq == "daily" or (freq == "weekly" and day.weekday() == weekday) or (freq == "monthly" and day.day == min(day_of_month, 28))
        if ok:
            cand = datetime(day.year, day.month, day.day, hh, mm, tzinfo=z).astimezone(UTC)
            if cand > after:
                return cand
        day += timedelta(days=1)
    raise AppError("Could not compute the next run", 500)


def schedule_next(s: ReportSchedule, after: datetime | None = None) -> None:
    s.next_run_at = next_run(s.frequency, s.time_of_day, s.weekday, s.day_of_month, s.timezone, after or _now()) if s.enabled else None


# ---------------------------------------------------------------- content
def _source(db: Session, s: ReportSchedule):
    if s.dashboard_id:
        d = db.get(Dashboard, s.dashboard_id)
        if not d or d.owner_id != s.owner_id:
            raise AppError("The dashboard for this schedule no longer exists", 404)
        return "dashboard", d, list(db.scalars(select(DashboardWidget).where(DashboardWidget.dashboard_id == d.id)).all())
    ds = db.get(Dataset, s.dataset_id) if s.dataset_id else None
    if not ds or ds.owner_id != s.owner_id or ds.kind != "table":
        raise AppError("The dataset for this schedule no longer exists", 404)
    return "dataset", ds, []


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_ " else "_" for c in name).strip()[:60] or "report"


def _long_csv(results: dict, widgets: list[DashboardWidget]) -> str:
    rows = []
    for w in sorted(widgets, key=lambda w: (w.y, w.x, w.id)):
        r = results.get(str(w.id)) or {}
        if r.get("kind") == "kpi":
            rows.append({"widget": w.title or r["label"], "label": r["label"], "series": "", "value": r["value"]})
        elif r.get("kind") == "chart":
            for pt in r["spec"]["data"]:
                for y in r["spec"]["y"]:
                    rows.append({"widget": w.title, "label": pt["x"], "series": y, "value": pt.get(y)})
        elif r.get("kind") == "table":
            for row in r["rows"]:
                for c in r["columns"]:
                    rows.append({"widget": w.title, "label": f"{c}", "series": "row", "value": row.get(c)})
    return pd.DataFrame(rows, columns=["widget", "label", "series", "value"]).to_csv(index=False)


def _dashboard_xlsx(d: Dashboard, results: dict, widgets: list[DashboardWidget]) -> bytes:
    buf = io.BytesIO()
    used: set[str] = set()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as xw:
        kp = [{"Metric": w.title or r["label"], "Value": r["value"]} for w in widgets if (r := results.get(str(w.id))) and r.get("kind") == "kpi"]
        pd.DataFrame(kp or [{"Metric": d.name, "Value": None}]).to_excel(xw, sheet_name="Summary", index=False)
        used.add("Summary")
        for w in sorted(widgets, key=lambda w: (w.y, w.x, w.id)):
            r = results.get(str(w.id)) or {}
            if r.get("kind") == "chart":
                frame = pd.DataFrame(r["spec"]["data"]).rename(columns={"x": r["drill"]["dimension"]})
            elif r.get("kind") == "table":
                frame = pd.DataFrame(r["rows"], columns=r["columns"])
            else:
                continue
            base = re.sub(r"[\[\]:*?/\\]", " ", (w.title or w.type))[:28].strip() or "Sheet"
            name, n = base, 2
            while name in used:
                name, n = f"{base[:25]} {n}", n + 1
            used.add(name)
            frame.to_excel(xw, sheet_name=name, index=False)
    return buf.getvalue()


def _dataset_pdf(ds: Dataset, df: pd.DataFrame, path: Path) -> None:
    st, fmt = rp.styles(), Fmt()
    doc, canvas_cls = rp._doc(path, ds.name, ds.name[:70])
    q = ds.quality or {}
    flow = [Paragraph("DATAPILOT AI  ·  DATA REPORT", st["brand"]), Spacer(1, 2), Paragraph(rp.esc(ds.name), st["title"]),
            Paragraph(f"Generated {datetime.now(UTC):%d %b %Y, %H:%M} UTC", st["meta"]), Spacer(1, 8),
            rp.kpi_grid([{"label": "Rows", "value": f"{len(df):,}"}, {"label": "Columns", "value": str(len(df.columns))},
                         {"label": "Data quality", "value": str(q.get("score", "n/a")), "note": f"Grade {q.get('grade', '-')}" if q else ""}], st), Spacer(1, 8),
            Paragraph("Columns", st["h2"])]
    rows = []
    for c in list(df.columns)[:40]:
        s = df[c]
        num = pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)
        rows.append([str(c), str(s.dtype), f"{int(s.isna().sum()):,}", f"{s.nunique():,}", fmt.num(s.mean()) if num and s.notna().any() else "", fmt.num(s.sum()) if num and s.notna().any() else ""])
    flow += [rp.data_table(["Column", "Type", "Missing", "Distinct", "Average", "Total"], rows, [3, 1.5, 1.2, 1.2, 1.5, 1.5], st, right={2, 3, 4, 5}),
             Spacer(1, 8), Paragraph("First rows", st["h2"])]
    head = df.head(15).iloc[:, :8]
    flow += [rp.data_table([str(c) for c in head.columns], [["" if pd.isna(v) else (fmt.num(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)[:30]) for v in r] for r in head.itertuples(index=False)],
                           [1] * len(head.columns), st)]
    doc.build(flow, canvasmaker=canvas_cls)


def build_attachments(db: Session, s: ReportSchedule) -> tuple[list[tuple[str, bytes, str]], str]:
    """-> ([(filename, bytes, mime)], source name). Raises AppError when the source is gone."""
    kind, src, widgets = _source(db, s)
    stamp = f"{datetime.now(UTC):%Y-%m-%d}"
    base = f"{_safe(src.name)}_{stamp}"
    out: list[tuple[str, bytes, str]] = []
    tmp = Path(tempfile.mkstemp(suffix=".pdf", prefix="sched-")[1])
    try:
        if kind == "dashboard":
            results = dash_svc.compute(db, src, widgets, [], {})
            if "pdf" in s.formats:
                dash_svc.render_pdf(tmp, src, widgets, results, [])
                out.append((f"{base}.pdf", tmp.read_bytes(), MIME["pdf"]))
            if "xlsx" in s.formats:
                out.append((f"{base}.xlsx", _dashboard_xlsx(src, results, widgets), MIME["xlsx"]))
            if "csv" in s.formats:
                out.append((f"{base}.csv", _long_csv(results, widgets).encode("utf-8-sig"), MIME["csv"]))
        else:
            df = dash_svc.frame(src)
            capped = df.head(MAX_ROWS)
            if "pdf" in s.formats:
                _dataset_pdf(src, df, tmp)
                out.append((f"{base}.pdf", tmp.read_bytes(), MIME["pdf"]))
            if "xlsx" in s.formats:
                b = io.BytesIO()
                capped.to_excel(b, index=False, engine="xlsxwriter")
                out.append((f"{base}.xlsx", b.getvalue(), MIME["xlsx"]))
            if "csv" in s.formats:
                out.append((f"{base}.csv", capped.to_csv(index=False).encode("utf-8-sig"), MIME["csv"]))
    finally:
        tmp.unlink(missing_ok=True)
    return out, src.name


# ---------------------------------------------------------------- delivery
def _body(s: ReportSchedule, source: str, owner: User, attached: list[str]) -> str:
    link = appconfig.get("platform")["public_url"].rstrip("/")
    lines = [s.message.strip(), ""] if s.message.strip() else []
    lines += [f"Scheduled report: {s.name}", f"Source: {source}", f"Sent by DataPilot AI on behalf of {owner.name or owner.email}.", ""]
    lines += ["Attached: " + ", ".join(attached)] if attached else []
    lines += ["", f"Open DataPilot AI: {link}"]
    return "\n".join(lines)


def deliver(db: Session, s: ReportSchedule, trigger: str = "schedule") -> ReportDelivery:
    """Build and send one run. Never raises; the outcome is on the returned delivery and the schedule."""
    owner = db.get(User, s.owner_id)
    targets = list(s.retry_recipients or s.recipients) if trigger == "retry" else list(s.recipients)
    run = ReportDelivery(schedule_id=s.id, owner_id=s.owner_id, trigger=trigger, attempt=s.consecutive_failures + 1)
    db.add(run)
    db.commit()
    results: list[dict] = []
    err = ""
    try:
        if not owner:
            raise AppError("Owner account no longer exists")
        atts, source = build_attachments(db, s)
        total = sum(len(b) for _, b, _ in atts)
        if total > MAX_ATTACH_BYTES:
            raise AppError(f"The report is {total / 1048576:.0f} MB, over the {MAX_ATTACH_BYTES // 1048576} MB email limit. Remove a format or reduce the data.")
        run.attachments = [{"name": n, "bytes": len(b)} for n, b, _ in atts]
        subject = (s.subject.strip() or f"{s.name} — {datetime.now(UTC):%d %b %Y}")[:200]
        body = _body(s, source, owner, [n for n, _, _ in atts])
        for to in targets:
            ok, e = mailer.send_mail(to, subject, body, atts)
            results.append({"email": to, "ok": ok, "error": e[:200]})
    except AppError as e:
        err = e.message
    except Exception as e:  # noqa: BLE001
        log.exception("report schedule %s failed", s.id)
        err = f"Unexpected error: {type(e).__name__}"
    now = _now()
    sent = [r for r in results if r["ok"]]
    failed = [r["email"] for r in results if not r["ok"]]
    run.results, run.finished_at = results, now
    run.status = "failed" if (err or not sent) else "partial" if failed else "success"
    run.error = err or (results[0]["error"] if results and not sent else "")
    s.last_run_at, s.running_since = now, None
    if run.status == "success":
        s.consecutive_failures, s.retry_recipients, s.last_status = 0, [], "success"
        schedule_next(s, now)
    else:
        s.consecutive_failures += 1
        s.retry_recipients = failed if results else list(s.recipients)
        gave_up = trigger == "manual" or s.consecutive_failures > len(RETRY_DELAYS) or (err and "no longer exists" in err)
        if gave_up:
            s.last_status = run.status
            schedule_next(s, now) if trigger != "manual" else None
            if trigger != "manual":
                s.consecutive_failures, s.retry_recipients = 0, []
                _notify(db, s, run)
        else:
            s.last_status, s.next_run_at = "retrying", now + RETRY_DELAYS[s.consecutive_failures - 1]
    db.commit()
    ids = db.scalars(select(ReportDelivery.id).where(ReportDelivery.schedule_id == s.id).order_by(ReportDelivery.id.desc()).offset(KEEP_DELIVERIES)).all()
    if ids:
        db.query(ReportDelivery).filter(ReportDelivery.id.in_(ids)).delete(synchronize_session=False)
        db.commit()
    return run


def _notify(db: Session, s: ReportSchedule, run: ReportDelivery) -> None:
    db.add(Notification(owner_id=s.owner_id, kind="report_failed", title=f"Scheduled report failed: {s.name}",
                        body=(run.error or "Some recipients could not be reached.")[:500], link="/reports"))
    db.commit()


def claim_due(db: Session, limit: int = 5) -> list[int]:
    now = _now()
    stale = now - CLAIM_TIMEOUT
    ids = db.scalars(select(ReportSchedule.id).where(ReportSchedule.enabled.is_(True), ReportSchedule.next_run_at.is_not(None), ReportSchedule.next_run_at <= now,
                                                     (ReportSchedule.running_since.is_(None)) | (ReportSchedule.running_since < stale)).limit(limit)).all()
    won = []
    for i in ids:
        r = db.execute(update(ReportSchedule).where(ReportSchedule.id == i, (ReportSchedule.running_since.is_(None)) | (ReportSchedule.running_since < stale)).values(running_since=now))
        db.commit()
        if r.rowcount:
            won.append(i)
    return won


def run_due(db: Session) -> int:
    n = 0
    for i in claim_due(db):
        s = db.get(ReportSchedule, i)
        if s:
            deliver(db, s, "retry" if s.consecutive_failures else "schedule")
            n += 1
    return n
