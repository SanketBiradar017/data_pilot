"""Dashboard widget queries: a small, whitelisted aggregation language over a DataFrame.

Nothing user-supplied is ever executed: column names are checked against the dataset, operators and aggregations come from fixed sets,
and output sizes are capped. Used by the interactive dashboard, shared dashboards and the PDF export, so all three show identical numbers."""
from __future__ import annotations

import pandas as pd

from backend.app.analytics.utils import jsonable
from backend.app.core.exceptions import AppError

AGGS = ("sum", "avg", "count", "min", "max", "nunique")
OPS = ("eq", "ne", "in", "gte", "lte", "between", "contains")
TYPES = ("kpi", "bar", "line", "pie", "table")
GRAINS = ("day", "week", "month", "quarter", "year")
MAX_FILTERS, MAX_IN, MAX_DRILL, MAX_LIMIT, TABLE_ROWS, TABLE_COLS = 20, 200, 4, 50, 100, 12


def _col(df: pd.DataFrame, name, what: str = "column") -> str:
    if not isinstance(name, str) or name not in df.columns:
        raise AppError(f"Unknown {what} '{str(name)[:60]}'", 422)
    return name


def validate_config(wtype: str, cfg: dict, df: pd.DataFrame) -> dict:
    """Return a cleaned copy of a widget config or raise 422."""
    if wtype not in TYPES:
        raise AppError(f"Widget type must be one of {', '.join(TYPES)}", 422)
    cfg = cfg or {}
    out: dict = {}
    if wtype == "table":
        cols = [_col(df, c) for c in (cfg.get("columns") or list(df.columns[:6]))][:TABLE_COLS]
        out["columns"] = cols
        if cfg.get("sort_by"):
            out["sort_by"] = _col(df, cfg["sort_by"])
            out["sort_desc"] = bool(cfg.get("sort_desc", True))
        return out
    m = cfg.get("metric") or {}
    agg = m.get("agg", "count")
    if agg not in AGGS:
        raise AppError(f"Aggregation must be one of {', '.join(AGGS)}", 422)
    column = m.get("column")
    if agg == "count" and not column:
        out["metric"] = {"agg": "count", "column": None}
    else:
        column = _col(df, column, "metric column")
        if agg in ("sum", "avg") and not pd.api.types.is_numeric_dtype(df[column]):
            raise AppError(f"'{column}' is not numeric, so it cannot be summed or averaged", 422)
        out["metric"] = {"agg": agg, "column": column}
    if wtype == "kpi":
        return out
    out["dimension"] = _col(df, cfg.get("dimension"), "dimension")
    if wtype == "line" and cfg.get("grain"):
        if cfg["grain"] not in GRAINS:
            raise AppError(f"Time grain must be one of {', '.join(GRAINS)}", 422)
        out["grain"] = cfg["grain"]
    out["limit"] = max(1, min(int(cfg.get("limit") or 12), MAX_LIMIT))
    out["sort"] = cfg.get("sort") if cfg.get("sort") in ("value_desc", "value_asc", "label_asc") else ("label_asc" if wtype == "line" else "value_desc")
    drill = [_col(df, c) for c in (cfg.get("drill") or [])][:MAX_DRILL]
    if drill:
        if drill[0] != out["dimension"]:
            drill = [out["dimension"], *[c for c in drill if c != out["dimension"]]][:MAX_DRILL]
        out["drill"] = drill
    return out


def _as_dates(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, errors="coerce", utc=True).dt.tz_localize(None)


def _coerce(s: pd.Series, v):
    """Cast a filter value to the column's kind (numbers, dates) so comparisons are meaningful."""
    if pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s):
        try:
            return float(v)
        except (TypeError, ValueError):
            raise AppError("That filter needs a number", 422) from None
    if pd.api.types.is_datetime64_any_dtype(s):
        d = pd.to_datetime(v, errors="coerce", utc=True)
        if pd.isna(d):
            raise AppError("That filter needs a valid date", 422)
        return d.tz_localize(None)
    return v


def apply_filters(df: pd.DataFrame, filters: list[dict] | None) -> pd.DataFrame:
    """Filters on columns this frame doesn't have are skipped (a dashboard filter spans datasets); unknown OPERATORS are errors."""
    filters = (filters or [])[:MAX_FILTERS]
    mask = pd.Series(True, index=df.index)
    for f in filters:
        if not isinstance(f, dict):
            raise AppError("Malformed filter", 422)
        op, col, val = f.get("op"), f.get("column"), f.get("value")
        if op not in OPS:
            raise AppError(f"Filter operator must be one of {', '.join(OPS)}", 422)
        if col not in df.columns:
            continue
        s = df[col]
        if pd.api.types.is_datetime64_any_dtype(s):
            s = s.dt.tz_localize(None) if s.dt.tz is not None else s
        if op == "eq":
            mask &= s == _coerce(s, val)
        elif op == "ne":
            mask &= s != _coerce(s, val)
        elif op == "in":
            vals = val if isinstance(val, list) else [val]
            mask &= s.isin([_coerce(s, v) for v in vals[:MAX_IN]])
        elif op == "gte":
            mask &= s >= _coerce(s, val)
        elif op == "lte":
            mask &= s <= _coerce(s, val)
        elif op == "between":
            if not isinstance(val, list) or len(val) != 2:
                raise AppError("'between' needs two values", 422)
            mask &= (s >= _coerce(s, val[0])) & (s <= _coerce(s, val[1]))
        elif op == "contains":
            mask &= s.astype(str).str.contains(str(val)[:100], case=False, regex=False, na=False)
    return df[mask]


def _aggregate(g, agg: str, column: str | None):
    if agg == "count":
        return g.size() if column is None else g[column].count()
    return {"sum": g[column].sum, "avg": g[column].mean, "min": g[column].min, "max": g[column].max, "nunique": g[column].nunique}[agg]()


def _scalar(df: pd.DataFrame, agg: str, column: str | None):
    if agg == "count":
        return int(len(df)) if column is None else int(df[column].count())
    s = df[column]
    v = {"sum": s.sum, "avg": s.mean, "min": s.min, "max": s.max, "nunique": s.nunique}[agg]()
    return None if pd.isna(v) else v


def metric_name(m: dict) -> str:
    return "Rows" if m["agg"] == "count" and not m["column"] else f"{m['agg'].title() if m['agg'] != 'avg' else 'Average'} of {m['column']}" if m["agg"] != "nunique" else f"Distinct {m['column']}"


def _bucket(s: pd.Series, grain: str | None) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(s) or (grain and not pd.api.types.is_numeric_dtype(s)):
        d = _as_dates(s) if not pd.api.types.is_datetime64_any_dtype(s) else (s.dt.tz_localize(None) if s.dt.tz is not None else s)
        if d.notna().sum() >= max(1, int(len(d) * 0.5)) or pd.api.types.is_datetime64_any_dtype(s):
            freq = {"day": "D", "week": "W", "month": "M", "quarter": "Q", "year": "Y"}[grain or "month"]
            return d.dt.to_period(freq).astype(str).where(d.notna())
    return s


def run_widget(df: pd.DataFrame, wtype: str, cfg: dict, title: str = "", filters: list[dict] | None = None, drill: list | None = None) -> dict:
    """Execute one widget. `cfg` must already be validated. `drill` = values chosen so far along cfg['drill'] (one per level)."""
    full_rows = len(df)
    df = apply_filters(df, filters)
    if wtype == "table":
        cols = cfg["columns"]
        d = df
        if cfg.get("sort_by"):
            d = d.sort_values(cfg["sort_by"], ascending=not cfg.get("sort_desc", True), na_position="last")
        page = d[cols].head(TABLE_ROWS)
        return {"kind": "table", "title": title, "columns": cols, "rows": jsonable(page.to_dict("records")), "total": int(len(d)), "rows_used": int(len(df)), "rows_in_source": full_rows}
    m = cfg["metric"]
    name = metric_name(m)
    if wtype == "kpi":
        return {"kind": "kpi", "title": title, "label": name, "value": jsonable(_scalar(df, m["agg"], m["column"])), "rows_used": int(len(df)), "rows_in_source": full_rows}
    path = cfg.get("drill") or [cfg["dimension"]]
    picked = list(drill or [])[: len(path) - 1]
    dim = path[len(picked)]
    extra = [{"column": path[i], "op": "eq", "value": v} for i, v in enumerate(picked)]
    d = apply_filters(df, extra)
    key = _bucket(d[dim], cfg.get("grain") if len(picked) == 0 and dim == cfg["dimension"] else None)
    work = d.assign(_k=key).dropna(subset=["_k"])
    g = work.groupby("_k", sort=False)
    res = _aggregate(g, m["agg"], m["column"]).rename(name)
    sort = cfg.get("sort", "value_desc")
    res = res.sort_index() if sort == "label_asc" else res.sort_values(ascending=(sort == "value_asc"))
    total_groups = len(res)
    if wtype == "line":
        res = res.tail(cfg.get("limit", 50) * 4)   # time series keep the most recent points
    else:
        res = res.head(cfg.get("limit", 12))
    data = [{"x": str(k), name: jsonable(v)} for k, v in res.items()]
    return {"kind": "chart", "title": title, "spec": {"type": wtype, "title": title, "x": "x", "y": [name], "data": data, "integer": m["agg"] in ("count", "nunique")},
            "drill": {"path": path, "level": len(picked), "values": picked, "dimension": dim, "can_drill": len(picked) < len(path) - 1},
            "truncated": total_groups > len(res), "rows_used": int(len(d)), "rows_in_source": full_rows}


def distinct_values(df: pd.DataFrame, column: str, limit: int = 200) -> dict:
    s = df[_col(df, column)]
    if pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s):
        return {"kind": "range", "min": jsonable(s.min()), "max": jsonable(s.max())}
    if pd.api.types.is_datetime64_any_dtype(s):
        return {"kind": "date", "min": jsonable(s.min()), "max": jsonable(s.max())}
    vals = s.dropna().astype(str).value_counts().head(limit)
    return {"kind": "select", "values": list(vals.index), "truncated": s.nunique() > limit}
