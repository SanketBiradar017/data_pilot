"""What-if scenario simulation: change price, volume, operating costs and discounts, then compare projected revenue,
profit and margin against actual historical performance.

The projection model is deliberately small and explicit so it can be explained and reproduced exactly in the
browser (frontend/src/lib/whatif.ts mirrors `project`; both are pinned by the same golden test vectors):

    price_factor  = (1 + price%) * (1 - discount% * reach%)
    volume_factor = max(0, (1 + volume%) * (1 + elasticity * (price_factor - 1)))
    revenue       = actual_revenue * price_factor * volume_factor
    cost          = actual_cost * ((1 - fixed%) * volume_factor + fixed%) * (1 + cost%)
    profit        = revenue - cost                    margin = profit / revenue

Baseline numbers are actuals summed from the dataset. Everything produced from assumptions is an ESTIMATE."""
from __future__ import annotations

import math

import pandas as pd

from backend.app.analytics.roles import detect_roles
from backend.app.analytics.scenario import elasticity_hint
from backend.app.analytics.utils import infer_types, jsonable
from backend.app.core.exceptions import AppError

DISCLAIMER = ("These are model ESTIMATES built from the assumptions you set. They are not observed data and will differ from reality "
              "if customers, competitors or costs behave differently.")

KEYS = ("price_pct", "volume_pct", "cost_pct", "discount_pct", "discount_reach_pct", "elasticity", "fixed_cost_pct")
DEFAULTS = {"price_pct": 0.0, "volume_pct": 0.0, "cost_pct": 0.0, "discount_pct": 0.0, "discount_reach_pct": 100.0, "elasticity": 0.0, "fixed_cost_pct": 0.0}
LIMITS = {"price_pct": (-90, 500), "volume_pct": (-100, 500), "cost_pct": (-50, 500), "discount_pct": (0, 99), "discount_reach_pct": (0, 100),
          "elasticity": (-10, 10), "fixed_cost_pct": (0, 100)}
LABELS = {"price_pct": "Selling price", "volume_pct": "Sales volume", "cost_pct": "Operating costs", "discount_pct": "Discount",
          "discount_reach_pct": "Discount reach", "elasticity": "Demand sensitivity", "fixed_cost_pct": "Fixed-cost share"}
WINDOWS = {"all": None, "last_12": 12, "last_6": 6, "last_3": 3}
MAX_SCENARIOS = 5
MAX_SERIES = 36


def clean_assumptions(a: dict | None) -> dict:
    """Fill defaults and reject anything non-finite or outside the supported range."""
    out = dict(DEFAULTS)
    for k, v in (a or {}).items():
        if k not in DEFAULTS:
            raise AppError(f"Unknown assumption '{k}'")
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise AppError(f"{LABELS[k]} must be a number") from None
        if not math.isfinite(f):
            raise AppError(f"{LABELS[k]} must be a finite number")
        out[k] = f
    for k, (lo, hi) in LIMITS.items():
        if not lo <= out[k] <= hi:
            raise AppError(f"{LABELS[k]} must be between {lo} and {hi}")
    return out


def factors(a: dict) -> tuple[float, float]:
    """(price_factor, volume_factor) for a validated assumption set."""
    pf = (1 + a["price_pct"] / 100) * (1 - a["discount_pct"] * a["discount_reach_pct"] / 10000)
    vf = max(0.0, (1 + a["volume_pct"] / 100) * (1 + a["elasticity"] * (pf - 1)))
    return pf, vf


def project(rev: float, cost: float | None, qty: float | None, a: dict) -> dict:
    """Projected totals for actual revenue / cost / quantity under assumptions `a` (already validated)."""
    pf, vf = factors(a)
    r = rev * pf * vf
    out = {"revenue": r, "price_factor": pf, "volume_factor": vf}
    if qty is not None:
        out["quantity"] = qty * vf
    if cost is not None:
        phi = a["fixed_cost_pct"] / 100
        c = cost * ((1 - phi) * vf + phi) * (1 + a["cost_pct"] / 100)
        out["cost"] = c
        out["profit"] = r - c
        out["margin"] = (r - c) / r * 100 if r > 1e-9 else None
    return out


def _actual(rev: float, cost: float | None, qty: float | None) -> dict:
    out: dict = {"revenue": rev}
    if qty is not None:
        out["quantity"] = qty
    if cost is not None:
        out.update(cost=cost, profit=rev - cost, margin=(rev - cost) / rev * 100 if rev > 1e-9 else None)
    return out


# ---------------------------------------------------------------- baseline
def _num(df: pd.DataFrame, col: str | None, label: str, required: bool = False) -> str | None:
    if not col:
        if required:
            raise AppError(f"Choose the {label} column")
        return None
    if col not in df.columns:
        raise AppError(f"Unknown column '{col}'")
    if not pd.api.types.is_numeric_dtype(df[col]):
        raise AppError(f"'{col}' must be a numeric column ({label})")
    return col


def prepare(df: pd.DataFrame, revenue: str | None, cost: str | None, quantity: str | None, date_col: str | None, window: str) -> dict:
    """Resolve columns, apply the period window and return the actual totals and monthly series."""
    if window not in WINDOWS:
        raise AppError("Unknown baseline period")
    df = infer_types(df)
    roles = detect_roles(df)
    revenue = _num(df, revenue or roles["revenue"], "revenue", required=True)
    cost = _num(df, cost or roles["cost"], "cost")
    quantity = _num(df, quantity or roles["quantity"], "quantity")
    date = date_col or roles["date"]
    if date_col and (date_col not in df.columns or not pd.api.types.is_datetime64_any_dtype(df[date_col])):
        raise AppError(f"'{date_col}' is not a date column")
    notes: list[str] = []
    d = df
    need = [c for c in (revenue, cost) if c]
    ok = d[need].notna().all(axis=1)
    if not ok.all():
        notes.append(f"{int((~ok).sum())} of {len(d)} rows have a missing revenue or cost value and were excluded so profit compares like with like.")
        d = d[ok]
    label = "all data"
    if WINDOWS[window]:
        if not date:
            raise AppError("A date column is needed to limit the baseline to recent months")
        d = d.dropna(subset=[date])
        per = d[date].dt.to_period("M")
        keep = sorted(per.unique())[-WINDOWS[window]:]
        d = d[per.isin(keep)]
        label = f"last {len(keep)} month{'s' if len(keep) != 1 else ''}"
    if d.empty:
        raise AppError("No rows in the selected baseline period")
    rev = float(d[revenue].sum())
    if rev <= 0:
        raise AppError("Actual revenue must be positive to simulate scenarios")
    c = float(d[cost].sum()) if cost else None
    if c is not None and c < 0:
        raise AppError("Actual cost is negative; check the cost column")
    q = float(d[quantity].sum()) if quantity else None
    series: list[dict] = []
    if date:
        dd = d.dropna(subset=[date])
        if len(dd):
            g = dd.groupby(dd[date].dt.to_period("M"))
            agg = g[[x for x in (revenue, cost, quantity) if x]].sum().sort_index().tail(MAX_SERIES)
            for p, row in agg.iterrows():
                s = {"period": str(p), "revenue": float(row[revenue])}
                if cost:
                    s["cost"] = float(row[cost])
                if quantity:
                    s["quantity"] = float(row[quantity])
                series.append(s)
    return {"df": d, "columns": {"revenue": revenue, "cost": cost, "quantity": quantity, "date": date}, "scope": label,
            "rows": int(len(d)), "revenue": rev, "cost": c, "quantity": q, "series": series, "notes": notes, "roles": roles}


def _growth_sd(vals: list[float]) -> float | None:
    s = pd.Series(vals, dtype=float)
    s = s[s > 0]
    if len(s) < 4:
        return None
    g = s.pct_change().dropna() * 100
    sd = float(g.std(ddof=1))
    return sd if math.isfinite(sd) else None


def _clamp(x: float | None, lo: float, hi: float, default: float) -> float:
    return round(min(hi, max(lo, x if x is not None else default)), 1)


def suggest(base: dict) -> dict:
    """Best / expected / worst presets from the data's own month-to-month variability (about one standard deviation)."""
    s = base["series"]
    qty_key = "quantity" if base["quantity"] is not None else "revenue"
    vol_sd = _clamp(_growth_sd([x.get(qty_key, 0) for x in s]), 3, 30, 10)
    cost_sd = _clamp(_growth_sd([x.get("cost", 0) for x in s]) if base["cost"] is not None else None, 2, 20, 5)
    price_sd = None
    if base["quantity"] is not None:
        price_sd = _growth_sd([x["revenue"] / x["quantity"] for x in s if x.get("quantity")])
    price_sd = _clamp(price_sd, 1, 15, 3)
    derived = len(s) >= 4
    basis = ("Ranges use about one standard deviation of your own month-to-month changes." if derived
             else "Not enough monthly history to measure variability, so typical default ranges are used.")
    return {
        "basis": basis, "derived_from_history": derived,
        "worst": {"price_pct": -round(price_sd / 2, 1), "volume_pct": -vol_sd, "cost_pct": cost_sd, "discount_pct": 5.0},
        "expected": {},
        "best": {"price_pct": round(price_sd / 2, 1), "volume_pct": vol_sd, "cost_pct": -round(cost_sd / 2, 1), "discount_pct": 0.0},
        "spread": {"volume_sd": vol_sd, "cost_sd": cost_sd, "price_sd": price_sd},
    }


def baseline(df: pd.DataFrame, revenue: str | None, cost: str | None, quantity: str | None, date_col: str | None, window: str) -> dict:
    b = prepare(df, revenue, cost, quantity, date_col, window)
    roles = b["roles"]
    hint = elasticity_hint(b["df"], roles["price"], b["columns"]["quantity"])
    el = hint.get("elasticity") if hint and hint.get("available") else None
    notes = list(b["notes"])
    if b["cost"] is None:
        notes.append("No cost column was found, so profit and margin cannot be projected. Choose one to enable them.")
    return jsonable({
        "columns": b["columns"], "scope": b["scope"], "rows": b["rows"], "actual": _actual(b["revenue"], b["cost"], b["quantity"]), "series": b["series"],
        "suggest": suggest(b), "elasticity": {"value": round(max(-10, min(10, el)), 2) if el is not None else None, "hint": hint, "assumed_default": -1.0},
        "options": {"numeric": roles["measures"], "date": [c for c in b["df"].columns if pd.api.types.is_datetime64_any_dtype(b["df"][c])], "windows": list(WINDOWS)},
        "notes": notes, "limits": {k: list(v) for k, v in LIMITS.items()},
    })


# ---------------------------------------------------------------- analysis
def _clean_scenarios(scenarios: list[dict]) -> list[dict]:
    if not scenarios:
        raise AppError("Add at least one scenario")
    if len(scenarios) > MAX_SCENARIOS:
        raise AppError(f"At most {MAX_SCENARIOS} scenarios can be compared")
    out, seen = [], set()
    for i, s in enumerate(scenarios):
        name = str(s.get("name") or f"Scenario {i + 1}").strip()[:60] or f"Scenario {i + 1}"
        if name.lower() in seen:
            raise AppError(f"Scenario names must be unique ('{name}')")
        seen.add(name.lower())
        out.append({"name": name, "kind": s.get("kind") if s.get("kind") in ("worst", "expected", "best", "custom") else "custom",
                    "assumptions": clean_assumptions(s.get("assumptions"))})
    return out


def sensitivity(rev: float, cost: float | None, qty: float | None, a: dict, step: float = 10.0) -> list[dict]:
    """Profit (or revenue) impact of moving each driver by ±step while holding the others at scenario values."""
    metric = "profit" if cost is not None else "revenue"
    base = project(rev, cost, qty, a)[metric]
    rows = []
    for key in ("price_pct", "volume_pct", "cost_pct", "discount_pct"):
        if key == "cost_pct" and cost is None:
            continue
        res = []
        for sign in (-1, 1):
            b = dict(a)
            b[key] = min(LIMITS[key][1], max(LIMITS[key][0], a[key] + sign * step))
            res.append(project(rev, cost, qty, b)[metric] - base)
        rows.append({"driver": key, "label": LABELS[key], "down": res[0], "up": res[1], "swing": abs(res[1] - res[0])})
    rows.sort(key=lambda r: -r["swing"])
    return rows


def break_even_volume(rev: float, cost: float | None, a: dict) -> float | None:
    """Volume change (%) needed for the scenario to match ACTUAL profit, holding price/cost assumptions (None if unreachable)."""
    if cost is None:
        return None
    pf = (1 + a["price_pct"] / 100) * (1 - a["discount_pct"] * a["discount_reach_pct"] / 10000)
    phi, cm = a["fixed_cost_pct"] / 100, 1 + a["cost_pct"] / 100
    denom = rev * pf - cost * (1 - phi) * cm
    if denom <= 1e-9:
        return None
    vf = ((rev - cost) + cost * phi * cm) / denom
    base_vf = max(1e-9, 1 + a["elasticity"] * (pf - 1))
    return (vf / base_vf - 1) * 100


def _fmt(x: float | None, mode: str = "standard", pct: bool = False) -> str:
    if x is None:
        return "n/a"
    if pct:
        return f"{x:.1f}%"
    sign = "-" if x < 0 else ""
    v = abs(x)
    if v >= 1e7 and mode != "standard":
        n = f"{v / 1e7:.2f} Cr"
    elif v >= 1e5 and mode != "standard":
        n = f"{v / 1e5:.2f} L"
    elif v >= 1e9:
        n = f"{v / 1e9:.2f}B"
    elif v >= 1e6:
        n = f"{v / 1e6:.2f}M"
    else:
        n = f"{v:,.0f}"
    return f"{sign}{'₹' if mode == 'inr' else ''}{n}"


def _stmt(kind: str, text: str) -> dict:
    return {"kind": kind, "text": text}


def build_insights(res: dict, mode: str = "standard") -> list[dict]:
    """Plain-language findings computed from the projected numbers (no model involved)."""
    act = res["actual"]
    has_cost = "profit" in act
    key = "profit" if has_cost else "revenue"
    out: list[dict] = []
    scn = res["scenarios"]
    by = {s["kind"]: s for s in scn}
    for s in scn:
        p = s["projected"]
        d, pc = p[key] - act[key], (p[key] - act[key]) / abs(act[key]) * 100 if act[key] else None
        verb = "increase" if d >= 0 else "decrease"
        txt = f"{s['name']}: projected {key} of {_fmt(p[key], mode)}, a {verb} of {_fmt(abs(d), mode)}" + (f" ({_fmt(abs(pc), mode, True)})" if pc is not None else "") + f" versus actual {_fmt(act[key], mode)}."
        if has_cost and p.get("margin") is not None and act.get("margin") is not None:
            txt += f" Profit margin moves from {_fmt(act['margin'], mode, True)} to {_fmt(p['margin'], mode, True)}."
        out.append(_stmt("finding", txt))
    if "best" in by and "worst" in by:
        lo, hi = by["worst"]["projected"][key], by["best"]["projected"][key]
        out.append(_stmt("range", f"Outcome range: {key} could land between {_fmt(lo, mode)} (worst case) and {_fmt(hi, mode)} (best case), a spread of {_fmt(hi - lo, mode)}."))
        if has_cost and lo < 0:
            out.append(_stmt("risk", f"In the worst case the business would make a loss of {_fmt(abs(lo), mode)}. Consider cost controls or limiting discounts before taking this risk."))
        elif has_cost and by["worst"]["projected"].get("margin") is not None and act.get("margin") is not None and by["worst"]["projected"]["margin"] < act["margin"] - 5:
            out.append(_stmt("risk", f"The worst case cuts profit margin by {_fmt(act['margin'] - by['worst']['projected']['margin'], mode, True)[:-1]} points, which leaves less room for error."))
    focus = by.get("expected") or scn[0]
    sens = focus["sensitivity"]
    if sens and sens[0]["swing"] > 0:
        top = sens[0]
        out.append(_stmt("driver", f"Biggest lever in {focus['name']}: {top['label'].lower()}. A 10-point move changes {key} by about {_fmt(abs(top['up']), mode)} either way."))
    be = focus.get("break_even_volume_pct")
    if has_cost and be is not None and (focus["projected"]["profit"] < act["profit"] - 1e-9):
        out.append(_stmt("opportunity", f"To hold today's profit under the {focus['name']} assumptions, sales volume would need to change by about {_fmt(be, mode, True)} from current levels."))
    a = focus["assumptions"]
    if a["price_pct"] > 0 and a["elasticity"] == 0:
        out.append(_stmt("caution", "The price increase assumes demand does not react (demand sensitivity 0). Customers usually buy less when prices rise, so try a negative sensitivity such as -1."))
    if a["discount_pct"] > 0 and a["elasticity"] >= 0:
        out.append(_stmt("caution", "A discount only pays off if it lifts volume. With demand sensitivity at or above 0 the model assumes no volume gain."))
    if has_cost:
        best_name = max(scn, key=lambda s: s["projected"]["profit"])["name"]
        out.append(_stmt("recommendation", f"Highest projected profit comes from {best_name}. Validate its assumptions against recent trends before acting on them."))
    return out


def simulate(df: pd.DataFrame, scenarios: list[dict], revenue: str | None = None, cost: str | None = None, quantity: str | None = None,
             date_col: str | None = None, window: str = "all", number_mode: str = "standard") -> dict:
    b = prepare(df, revenue, cost, quantity, date_col, window)
    scn = _clean_scenarios(scenarios)
    rev, c, q = b["revenue"], b["cost"], b["quantity"]
    actual = _actual(rev, c, q)
    out = []
    for s in scn:
        a = s["assumptions"]
        proj = project(rev, c, q, a)
        key = "profit" if c is not None else "revenue"
        out.append({
            "name": s["name"], "kind": s["kind"], "assumptions": a, "projected": proj,
            "delta": {k: proj[k] - actual[k] for k in ("revenue", "cost", "profit", "quantity") if k in proj},
            "delta_pct": {k: (proj[k] - actual[k]) / abs(actual[k]) * 100 if actual[k] else None for k in ("revenue", "cost", "profit", "quantity") if k in proj},
            "margin_delta_pts": (proj["margin"] - actual["margin"]) if proj.get("margin") is not None and actual.get("margin") is not None else None,
            "monthly": [{"period": m["period"], **{k: v for k, v in project(m["revenue"], m.get("cost"), m.get("quantity"), a).items() if k in ("revenue", "cost", "profit")}} for m in b["series"]],
            "sensitivity": sensitivity(rev, c, q, a), "break_even_volume_pct": break_even_volume(rev, c, a),
            "metric": key,
        })
    res = {"kind": "whatif_estimate", "disclaimer": DISCLAIMER, "scope": b["scope"], "columns": b["columns"], "actual": actual, "actual_monthly": b["series"],
           "scenarios": out, "data_notes": b["notes"]}
    res["insights"] = build_insights(res, number_mode)
    return jsonable(res)


def summary(res: dict, mode: str = "standard") -> str:
    """Two or three sentences: where each scenario lands against actuals, the main risk and the main lever."""
    act = res["actual"]
    key = "profit" if "profit" in act else "revenue"
    parts = []
    for s in res["scenarios"]:
        v = s["projected"][key]
        pc = (v - act[key]) / abs(act[key]) * 100 if act[key] else None
        parts.append(f"{s['name']} {_fmt(v, mode)}" + (f" ({'+' if pc >= 0 else '-'}{abs(pc):.1f}%)" if pc is not None else ""))
    text = f"Against actual {key} of {_fmt(act[key], mode)}, the scenarios project: " + "; ".join(parts) + "."
    risk = next((i["text"] for i in res["insights"] if i["kind"] == "risk"), None)
    lever = next((i["text"] for i in res["insights"] if i["kind"] == "driver"), None)
    return " ".join(x for x in (text, risk, lever) if x)


def narrate(res: dict, mode: str = "standard") -> tuple[str, bool]:
    """Short business narrative. An LLM may rewrite it, but only if it adds no number that is not already in the summary."""
    from backend.app.analytics.story import polish

    text = summary(res, mode)
    out = polish(text, [])
    return out, out != text


__all__ = ["baseline", "simulate", "project", "factors", "clean_assumptions", "narrate"]
