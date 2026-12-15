"""Interactive dashboards: CRUD helpers, widget data computation, PDF export.

`compute()` is the single place widgets get their numbers, whether the viewer is the owner, someone with a share link, or the PDF exporter."""
from __future__ import annotations

import io
import logging
from collections import OrderedDict
from pathlib import Path

import pandas as pd
from reportlab.platypus import Image, KeepTogether, Paragraph, Spacer

from backend.app.analytics import widget_query as wq
from backend.app.core.exceptions import AppError
from backend.app.models import Dashboard, DashboardWidget, Dataset
from backend.app.services import datasets as ds_svc
from backend.app.services import report_pdf as rp
from backend.app.services.business_report import Fmt

log = logging.getLogger("datapilot.dashboards")
MAX_WIDGETS, MAX_DASHBOARDS, GRID_COLS = 30, 50, 12
_cache: OrderedDict[tuple, pd.DataFrame] = OrderedDict()


def frame(ds: Dataset) -> pd.DataFrame:
    """The dataset's table, cached by file + modification time so a dashboard with many widgets reads the file once, and refreshes show up at once."""
    f = ds_svc.resolve_path(ds.data_path)
    if ds.kind != "table" or not f:
        raise AppError("This data source has no table data", 422)
    key = (str(f), f.stat().st_mtime_ns)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    df = ds_svc.load_df(ds)
    _cache[key] = df
    while len(_cache) > 4:
        _cache.popitem(last=False)
    return df


def widget_out(w: DashboardWidget) -> dict:
    return {"id": w.id, "dataset_id": w.dataset_id, "type": w.type, "title": w.title, "config": w.config or {}, "x": w.x, "y": w.y, "w": w.w, "h": w.h}


def dashboard_out(d: Dashboard, widgets: list[DashboardWidget]) -> dict:
    return {"id": d.id, "name": d.name, "description": d.description, "filters": d.filters or [], "updated_at": d.updated_at.isoformat() if d.updated_at else None,
            "widgets": [widget_out(w) for w in sorted(widgets, key=lambda w: (w.y, w.x, w.id))]}


def clamp_box(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    w = max(2, min(int(w), GRID_COLS))
    return max(0, min(int(x), GRID_COLS - w)), max(0, int(y)), w, max(2, min(int(h), 12))


def first_free(widgets: list[DashboardWidget], w: int, h: int) -> tuple[int, int]:
    """Top-left-most free spot for a new w x h widget (scans rows then columns), so new widgets fill gaps instead of always going to the bottom."""
    w = max(2, min(w, GRID_COLS))
    y = 0
    while True:
        for x in range(0, GRID_COLS - w + 1):
            if not any(x < o.x + o.w and o.x < x + w and y < o.y + o.h and o.y < y + h for o in widgets):
                return x, y
        y += 1


def compute_widget(db, w: DashboardWidget, owner_id: int, filters: list[dict], drill: list | None) -> dict:
    ds = db.get(Dataset, w.dataset_id) if w.dataset_id else None
    if not ds or ds.owner_id != owner_id:    # a widget can only ever read its dashboard owner's data
        return {"kind": "error", "title": w.title, "error": "The data source for this widget is no longer available."}
    try:
        return wq.run_widget(frame(ds), w.type, w.config, w.title, filters, drill)
    except AppError as e:
        return {"kind": "error", "title": w.title, "error": e.message}
    except Exception as e:  # noqa: BLE001 - one broken widget must not blank the dashboard
        log.exception("widget %s failed", w.id)
        return {"kind": "error", "title": w.title, "error": f"Could not compute this widget ({type(e).__name__})."}


def compute(db, d: Dashboard, widgets: list[DashboardWidget], filters: list[dict] | None, drill: dict | None) -> dict:
    drill = drill or {}
    # a cross-filter created by clicking a widget ("source") is not applied to that widget itself, so it keeps showing all its bars
    return {str(w.id): compute_widget(db, w, d.owner_id, [f for f in (filters or []) if not (isinstance(f, dict) and f.get("source") == w.id)], drill.get(str(w.id)))
            for w in widgets}


def describe_filters(filters: list[dict]) -> str:
    parts = []
    for f in filters or []:
        v = f.get("value")
        parts.append(f"{f.get('column')} {f.get('op')} {', '.join(map(str, v)) if isinstance(v, list) else v}")
    return "; ".join(parts)


def render_pdf(path: Path, d: Dashboard, widgets: list[DashboardWidget], results: dict, filters: list[dict], fmt_mode: str = "standard") -> None:
    st, fmt = rp.styles(), Fmt(fmt_mode)
    doc, canvas_cls = rp._doc(path, d.name, d.name[:70])
    flow: list = [Paragraph("DATAPILOT AI  ·  DASHBOARD", st["brand"]), Spacer(1, 2), Paragraph(rp.esc(d.name), st["title"])]
    meta = (d.description + "  ·  " if d.description else "") + f"Generated {pd.Timestamp.now('UTC'):%d %b %Y, %H:%M} UTC"
    flow += [Paragraph(rp.esc(meta), st["meta"])]
    if filters:
        flow += [Paragraph(f"Filters applied: {rp.esc(describe_filters(filters))}", st["meta"])]
    flow += [Spacer(1, 8)]
    ordered = sorted(widgets, key=lambda w: (w.y, w.x, w.id))
    kpis = [{"label": r["label"] if not w.title else w.title, "value": fmt.num(r["value"]) if r.get("value") is not None else "n/a", "note": r["label"] if w.title else ""}
            for w in ordered if (r := results.get(str(w.id))) and r["kind"] == "kpi"]
    if kpis:
        flow += [rp.kpi_grid(kpis, st), Spacer(1, 8)]
    for w in ordered:
        r = results.get(str(w.id))
        if not r or r["kind"] == "kpi":
            continue
        if r["kind"] == "error":
            flow += [Paragraph(f"<b>{rp.esc(w.title or 'Widget')}</b>: {rp.esc(r['error'])}", st["small"]), Spacer(1, 6)]
        elif r["kind"] == "chart":
            png = rp.chart_png({**r["spec"], "type": "bar" if r["spec"]["type"] == "bar" else r["spec"]["type"]}, fmt, highlight=False)
            if png:
                note = f"Showing top {len(r['spec']['data'])} of the available groups." if r.get("truncated") else ""
                flow += [KeepTogether([Image(io.BytesIO(png), width=rp.CHART_W, height=rp.CHART_H, hAlign="CENTER"), Paragraph(rp.esc(note) or "&nbsp;", st["cap"])])]
        elif r["kind"] == "table":
            cols, rows = r["columns"], r["rows"][:30]
            body = [[("" if row.get(c) is None else (fmt.num(row[c]) if isinstance(row.get(c), (int, float)) and not isinstance(row.get(c), bool) else str(row[c])[:40])) for c in cols] for row in rows]
            right = {i for i, c in enumerate(cols) if rows and isinstance(rows[0].get(c), (int, float)) and not isinstance(rows[0].get(c), bool)}
            flow += [Paragraph(rp.esc(w.title or "Table"), st["h2"]), rp.data_table(cols, body, [1] * len(cols), st, right=right),
                     Paragraph(f"Showing {len(rows)} of {r['total']:,} rows.", st["small"]), Spacer(1, 8)]
    if len(flow) < 6:
        flow += [Paragraph("This dashboard has no widgets yet.", st["body"])]
    doc.build(flow, canvasmaker=canvas_cls)
