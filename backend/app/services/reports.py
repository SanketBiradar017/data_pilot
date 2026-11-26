"""PDF and Excel report rendering from a completed analysis."""
import logging
from datetime import UTC, datetime  # noqa: F401

import pandas as pd
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.models import Analysis, Report, User
from backend.app.services import entitlements as ent
from backend.app.services.business_report import Fmt
from backend.app.services.report_pdf import render_pdf

log = logging.getLogger(__name__)
_num = Fmt().num  # compact number text, kept importable for callers and tests

INDIGO = "#4f46e5"  # Excel header colour


def render_xlsx(path, report: dict) -> None:
    with pd.ExcelWriter(path, engine="xlsxwriter") as xw:
        wb = xw.book
        bold = wb.add_format({"bold": True, "bg_color": INDIGO, "font_color": "white"})
        wrap = wb.add_format({"text_wrap": True, "valign": "top"})
        ws = wb.add_worksheet("Executive Summary & Insights")
        xw.sheets["Executive Summary & Insights"] = ws
        ws.set_column(0, 0, 28)
        ws.set_column(1, 1, 100, wrap)
        ws.write(0, 0, report["title"], wb.add_format({"bold": True, "font_size": 14}))
        r = 2
        for label, val in [("Question", report["question"]), ("Answer", report["answer"]),
                           *[(k["label"], k["value"]) for k in report.get("kpis", [])]]:
            ws.write(r, 0, label, bold)
            ws.write(r, 1, val if not isinstance(val, float) else round(val, 3), wrap)
            r += 1
        r += 1
        for title, items in (("Insights", [i["text"] for i in report.get("insights", [])]),
                             ("Recommendations", report.get("recommendations", []))):
            ws.write(r, 0, title, bold)
            r += 1
            for it in items:
                ws.write(r, 1, it, wrap)
                r += 1
            r += 1
        cols, rows = report.get("result_columns") or [], report.get("result_rows") or []
        if cols:
            pd.DataFrame(rows, columns=cols).to_excel(xw, sheet_name="Query result", index=False)
            xw.sheets["Query result"].set_column(0, len(cols), 18)
        if report.get("sql"):
            pd.DataFrame({"sql": [report["sql"]]}).to_excel(xw, sheet_name="SQL", index=False)
        for n, c in enumerate(report.get("charts", [])[:6]):
            sheet = f"Chart data {n + 1}"
            pd.DataFrame(c["data"]).to_excel(xw, sheet_name=sheet, index=False)
        cit = report.get("citations") or []
        if cit:
            pd.DataFrame(cit).to_excel(xw, sheet_name="Citations", index=False)
        q = report.get("quality", {}).get("issues")
        if q:
            pd.DataFrame(q).to_excel(xw, sheet_name="Data quality", index=False)


def create_report(db: Session, user: User, analysis: Analysis, fmt: str, title: str | None) -> Report:
    ent.check_feature(db, user, "pdf_reports" if fmt == "pdf" else "excel_reports")
    ent.check_limit(db, user, "reports_per_month")
    report = (analysis.result or {}).get("report")
    if not report:
        from backend.app.core.exceptions import AppError

        raise AppError("Analysis has no completed report yet", 409)
    settings.ensure_dirs()
    rec = Report(owner_id=user.id, analysis_id=analysis.id, title=title or report["title"], format=fmt, file_path="")
    db.add(rec)
    db.flush()
    path = settings.report_directory / f"report_{rec.id}.{fmt}"
    _render(path, fmt, {**report, "title": rec.title}, _primary_frame(db, user, analysis))
    rec.file_path, rec.size_bytes = str(path), path.stat().st_size
    db.commit()
    return rec


def _primary_frame(db: Session, user: User, analysis: Analysis) -> tuple[pd.DataFrame | None, str | None]:
    """The analysed table, so the PDF can add best/worst performers and risks computed from the rows. None if it is gone."""
    try:
        from backend.app.services import datasets as ds_svc

        ids = (analysis.result or {}).get("dataset_ids") or ([analysis.dataset_id] if analysis.dataset_id else [])
        for i in ids:
            ds = ds_svc.get_dataset(db, user, i)
            if ds.kind == "table":
                return ds_svc.load_df(ds), ds.name
    except Exception:
        log.warning("report: could not load the dataset for analysis %s; rendering without row-level sections", analysis.id, exc_info=True)
    return None, None


def _render(path, fmt: str, report: dict, frame: tuple[pd.DataFrame | None, str | None] = (None, None)) -> None:
    if fmt == "pdf":
        render_pdf(path, report, frame[0], frame[1], report.get("mode"))
    else:
        render_xlsx(path, report)


def create_report_from_payload(db: Session, user: User, payload: dict, fmt: str, title: str | None = None, df: pd.DataFrame | None = None, dataset_name: str | None = None) -> Report:
    """Render a ready report dict (e.g. executive summary) without an analysis run."""
    ent.check_feature(db, user, "pdf_reports" if fmt == "pdf" else "excel_reports")
    ent.check_limit(db, user, "reports_per_month")
    settings.ensure_dirs()
    rec = Report(owner_id=user.id, analysis_id=None, title=title or payload["title"], format=fmt, file_path="")
    db.add(rec)
    db.flush()
    path = settings.report_directory / f"report_{rec.id}.{fmt}"
    _render(path, fmt, {**payload, "title": rec.title}, (df, dataset_name))
    rec.file_path, rec.size_bytes = str(path), path.stat().st_size
    db.commit()
    return rec


def executive_to_report(res: dict, dataset_name: str) -> dict:
    """Map an executive summary into the generic report structure used by the PDF / Excel renderers."""
    unit_fmt = lambda k: (f"{k['value']:,.0f}" if k["value"] is not None else "n/a")  # noqa: E731
    ins = ([{"text": "Risk: " + i["text"], "verified": i["verified"]} for i in res["risks"]]
           + [{"text": "Opportunity: " + i["text"], "verified": i["verified"]} for i in res["opportunities"]]
           + [{"text": "Finding: " + i["text"], "verified": i["verified"]} for i in res["findings"] if i not in res["risks"] and i not in res["opportunities"]])
    ver = res["verification"]
    ok = sum(bool(v["verified"]) for v in ver.values())
    return {"title": res["title"], "question": f"Management summary, {res['period']}", "answer": "\n".join(s["text"] for s in res["performance"]),
            "kpis": [{"label": k["label"].capitalize() + (f" ({k['change_pct']:+.1f}%)" if k.get("change_pct") is not None else ""), "value": unit_fmt(k)} for k in res["kpis"]],
            "insights": ins, "recommendations": [r["text"] for r in res["recommendations"]], "charts": res["charts"], "sql": None, "result_columns": [], "result_rows": [],
            "citations": [], "quality": {}, "validation": {"passed": ok, "total": len(ver)}, "datasets": [dataset_name],
            "executive": res, "kind": "executive", "mode": res.get("mode")}
