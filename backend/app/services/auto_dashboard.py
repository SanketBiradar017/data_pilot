"""Build a starter dashboard from a dataset automatically: KPI cards, a trend, breakdowns and a table, chosen from the data's own column roles.

Deterministic (no LLM): measures, dates and dimensions come from `analytics.roles.detect_roles`. Every widget config is validated with the same
function the manual editor uses, so a generated dashboard is always something the widget engine can run."""
from __future__ import annotations

import pandas as pd

from backend.app.analytics import widget_query as wq
from backend.app.analytics.roles import detect_roles, is_additive
from backend.app.core.exceptions import AppError
from backend.app.models import Dashboard, DashboardWidget, Dataset
from backend.app.services import dashboards as svc


def plan(df: pd.DataFrame) -> list[dict]:
    """Widget specs [{type, title, config, w, h}] in priority order."""
    r = detect_roles(df)
    measures = [c for c in r["measures"] if not str(c).lower().endswith("id") and df[c].nunique() > 1]
    main = r["revenue"] or next((c for c in measures if is_additive(c)), None) or (measures[0] if measures else None)
    dims = [d for d in r["dimensions"] if d != main][:3]
    out: list[dict] = [{"type": "kpi", "title": "Records", "config": {"metric": {"agg": "count", "column": None}}, "w": 3, "h": 2}]
    if main:
        agg = "sum" if is_additive(main) else "avg"
        out.append({"type": "kpi", "title": f"{'Total' if agg == 'sum' else 'Average'} {main}", "config": {"metric": {"agg": agg, "column": main}}, "w": 3, "h": 2})
        others = [c for c in measures if c != main][:2]
        for c in others:
            a = "sum" if is_additive(c) else "avg"
            out.append({"type": "kpi", "title": f"{'Total' if a == 'sum' else 'Average'} {c}", "config": {"metric": {"agg": a, "column": c}}, "w": 3, "h": 2})
    elif dims:
        out.append({"type": "kpi", "title": f"Distinct {dims[0]}", "config": {"metric": {"agg": "nunique", "column": dims[0]}}, "w": 3, "h": 2})
    metric = {"agg": "sum" if main and is_additive(main) else "avg" if main else "count", "column": main}
    if r["date"]:
        out.append({"type": "line", "title": f"{main or 'Records'} over time", "config": {"metric": metric, "dimension": r["date"], "grain": "month"}, "w": 8, "h": 4})
    if dims:
        out.append({"type": "bar", "title": f"{main or 'Records'} by {dims[0]}", "config": {"metric": metric, "dimension": dims[0], "limit": 10,
                                                                                              **({"drill": [dims[0], dims[1]]} if len(dims) > 1 else {})}, "w": 6, "h": 4})
    if len(dims) > 1 and df[dims[1]].nunique() <= 8:
        out.append({"type": "pie", "title": f"Share by {dims[1]}", "config": {"metric": metric, "dimension": dims[1], "limit": 8}, "w": 4, "h": 4})
    elif dims and not r["date"]:
        out.append({"type": "pie", "title": f"Share by {dims[0]}", "config": {"metric": {"agg": "count", "column": None}, "dimension": dims[0], "limit": 8}, "w": 4, "h": 4})
    out.append({"type": "table", "title": "Data preview", "config": {"columns": list(df.columns[:6]), **({"sort_by": main, "sort_desc": True} if main else {})}, "w": 12, "h": 5})
    return out


def create(db, user, ds: Dataset, name: str | None = None) -> tuple[Dashboard, list[DashboardWidget]]:
    if ds.kind != "table":
        raise AppError("Dashboards need a table dataset", 422)
    df = svc.frame(ds)
    d = Dashboard(owner_id=user.id, name=(name or f"{ds.name} dashboard")[:120])
    db.add(d)
    db.flush()
    widgets: list[DashboardWidget] = []
    for spec in plan(df):
        try:
            cfg = wq.validate_config(spec["type"], spec["config"], df)
        except AppError:
            continue            # skip a widget the data cannot support instead of failing the whole dashboard
        x, y = svc.first_free(widgets, spec["w"], spec["h"])
        w = DashboardWidget(dashboard_id=d.id, dataset_id=ds.id, type=spec["type"], title=spec["title"][:120], config=cfg, x=x, y=y, w=spec["w"], h=spec["h"])
        db.add(w)
        widgets.append(w)
    db.commit()
    return d, widgets
