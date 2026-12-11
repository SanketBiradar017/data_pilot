"""Stage 1: find KPI changes worth investigating, without being told which KPI or period.

A change is "notable" only if it is large compared with that KPI's own normal period-to-period variation (robust z-score on its
history), not merely large in absolute terms, and it still passes after Benjamini-Hochberg control across all KPIs scanned.
The latest *complete* period is compared with the one before it; partial periods are never compared."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats as sps

from backend.app.analytics.discovery import _grain
from backend.app.analytics.rca.budget import Budget
from backend.app.analytics.roles import detect_roles
from backend.app.analytics.root_cause import GRAIN_FREQ
from backend.app.analytics.utils import infer_types, is_code_column

MIN_HISTORY = 6          # prior period-to-period changes needed to judge "unusual for this KPI"
Z_NOTABLE = 2.5
MIN_REL_CHANGE = 3.0     # percent; a statistically odd 0.4% wobble is not worth anyone's time
Q_MAX = 0.10             # false-discovery rate
RECORDS = "n_records"
NOISE_FLOOR = {"pct": 0.5, "pp": 0.2}   # smallest period-to-period swing (in % or percentage points) that counts as noise


@dataclass
class Kpi:
    key: str                 # column name (or derived column) the KPI is built from
    label: str
    kind: str                # "additive" (sum of a column) | "ratio" (sum(num) / sum(den))
    num: str
    den: str | None = None
    unit: str = "currency"   # currency | count | pct


def humanize(c: str) -> str:
    return " ".join(str(c).replace("_", " ").split())


def prepare_frame(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Typed copy with derived columns used by KPIs: profit (revenue - cost) when absent, and a record counter."""
    d = infer_types(df).copy()
    roles = detect_roles(d)
    rev, cost = roles["revenue"], roles["cost"]
    if "profit" not in d.columns and rev and cost and rev != cost:
        d["profit"] = d[rev] - d[cost]
        roles["derived_profit"] = True
    if RECORDS not in d.columns:
        d[RECORDS] = 1
    return d, roles


def kpi_candidates(d: pd.DataFrame, roles: dict, limit: int = 8) -> list[Kpi]:
    nums = [c for c in roles["additive"] if c in d.columns and not is_code_column(c, d[c]) and c != RECORDS]
    rev = roles["revenue"] if roles["revenue"] in nums else None
    out: list[Kpi] = []
    order = [c for c in (rev, roles["cost"], "profit" if "profit" in d.columns else None, roles["quantity"]) if c and c in d.columns and c != RECORDS]
    for c in order + [c for c in nums if c not in order]:
        if c not in [k.num for k in out]:
            out.append(Kpi(c, humanize(c).capitalize(), "additive", c, None, "count" if c == roles["quantity"] else "currency"))
    out.append(Kpi(RECORDS, "Number of records", "additive", RECORDS, None, "count"))
    profit = "profit" if "profit" in d.columns else None
    if profit and rev:
        out.append(Kpi("margin", "Profit margin", "ratio", profit, rev, "pct"))
    if rev:
        out.append(Kpi("avg_value", f"Average {humanize(rev).lower()} per record", "ratio", rev, RECORDS, "currency"))
    return out[:limit]


def period_table(d: pd.DataFrame, date: str, grain: str) -> pd.DataFrame:
    """Per period: rows, distinct days with data, days in the period, and whether it is complete (>= 80% of days present)."""
    per = d[date].dt.to_period(GRAIN_FREQ[grain])
    day = d[date].dt.normalize()
    g = pd.DataFrame({"p": per, "day": day}).groupby("p")
    t = pd.DataFrame({"rows": g.size(), "days": g["day"].nunique()})
    t["span"] = [(p.end_time.normalize() - p.start_time.normalize()).days + 1 for p in t.index]
    t["complete"] = t["days"] >= 0.8 * t["span"]
    return t


def kpi_series(d: pd.DataFrame, k: Kpi, per: pd.Series) -> pd.Series:
    """KPI value per period. Ratios are sum(num)/sum(den) over the period (never an average of row ratios)."""
    if k.kind == "additive":
        return d.groupby(per)[k.num].sum(min_count=1)
    g = d.groupby(per)[[k.num, k.den]].sum()
    return (g[k.num] / g[k.den].where(g[k.den] != 0)).dropna()


def robust_z(history: list[float], latest: float, floor: float) -> tuple[float, float, float, float]:
    """How unusual is `latest` against the history of the same quantity? Median/MAD z-score with a noise floor and a heavy-tailed
    (Student t) p-value, so short histories are not over-trusted. -> (z, p, sigma, median)."""
    hv = np.asarray(history, dtype=float)
    med = float(np.median(hv))
    sigma = float(1.4826 * np.median(np.abs(hv - med)))
    if sigma < 1e-9:
        sigma = float(hv.std(ddof=1)) if len(hv) > 1 else 0.0
    sigma = max(sigma, floor)             # a near-constant history would make any wobble look astronomically significant
    z = (latest - med) / sigma
    return float(z), float(2 * sps.t.sf(abs(z), df=max(len(hv) - 1, 1))), sigma, med


def _measure(k: Kpi, prev: float, cur: float) -> float | None:
    """The change used to judge 'unusual': relative % for amounts, percentage points for ratios in %."""
    if k.kind == "ratio" and k.unit == "pct":
        return (cur - prev) * 100
    return (cur - prev) / abs(prev) * 100 if prev else None


def _changepoint(y: np.ndarray, rng: np.random.Generator, n_perm: int, min_seg: int = 3) -> dict | None:
    """Best single level shift (Welch t on every split) with a permutation p-value that accounts for having searched all splits."""
    n = len(y)
    if n < 2 * min_seg + 2:
        return None

    def best(v: np.ndarray) -> tuple[float, int]:
        c1, c2 = np.cumsum(v), np.cumsum(v * v)
        top, at = 0.0, -1
        for k in range(min_seg, n - min_seg + 1):
            n1, n2 = k, n - k
            m1, m2 = c1[k - 1] / n1, (c1[-1] - c1[k - 1]) / n2
            v1 = max((c2[k - 1] - n1 * m1 * m1) / max(n1 - 1, 1), 0.0)
            v2 = max(((c2[-1] - c2[k - 1]) - n2 * m2 * m2) / max(n2 - 1, 1), 0.0)
            se = np.sqrt(v1 / n1 + v2 / n2)
            t = abs(m2 - m1) / se if se > 1e-12 else 0.0
            if t > top:
                top, at = t, k
        return top, at

    t_obs, k = best(y)
    if k < 0:
        return None
    ge = sum(best(rng.permutation(y))[0] >= t_obs for _ in range(n_perm))
    before, after = float(y[:k].mean()), float(y[k:].mean())
    x = np.arange(n)
    r2 = float(np.corrcoef(x, y)[0, 1] ** 2) if y.std() > 0 else 0.0
    return {"index": k, "before_mean": before, "after_mean": after, "shift_pct": (after - before) / abs(before) * 100 if before else None,
            "t": float(t_obs), "p_perm": float((ge + 1) / (n_perm + 1)), "trend_like": bool(r2 > 0.7)}


def analyze_kpi(d: pd.DataFrame, k: Kpi, per: pd.Series, info: pd.DataFrame, grain: str, budget: Budget) -> dict | None:
    s = kpi_series(d, k, per).sort_index()
    comp = [p for p in s.index if bool(info.loc[p, "complete"])] if len(s) else []
    if len(comp) < 2:
        return None
    cur = comp[-1]
    prev = cur - 1
    if prev not in set(comp):
        return None
    cv, pv = float(s[cur]), float(s[prev])
    m_cur = _measure(k, pv, cv)
    cs = set(comp)
    hist = [(p, _measure(k, float(s[p - 1]), float(s[p]))) for p in comp if p < cur and (p - 1) in cs]
    hist = [(p, m) for p, m in hist if m is not None and np.isfinite(m)]
    n_hist = len(hist)
    out: dict = {"kpi": k.key, "label": k.label, "kind": k.kind, "unit": k.unit, "grain": grain, "current": str(cur), "previous": str(prev),
                 "current_value": cv, "previous_value": pv, "change": cv - pv, "change_pct": (cv - pv) / abs(pv) * 100 if pv else None,
                 "measure": "pp" if (k.kind == "ratio" and k.unit == "pct") else "pct", "measure_value": m_cur, "direction": "up" if cv >= pv else "down",
                 "n_history": n_hist, "z": None, "p": None, "q": None, "noise_sigma": None, "history_median": None, "seasonal": None, "level": None,
                 "changepoint": None, "incomplete_latest": None}
    last = s.index.max()
    if last != cur and not bool(info.loc[last, "complete"]):
        out["incomplete_latest"] = {"period": str(last), "days": int(info.loc[last, "days"]), "of": int(info.loc[last, "span"])}
    if m_cur is not None and n_hist >= MIN_HISTORY:
        z, p_val, sigma, med = robust_z([m for _, m in hist], m_cur, NOISE_FLOOR[out["measure"]])
        out.update(history_median=med, noise_sigma=sigma, z=z, p=p_val)
        if grain == "month":
            same = [m for p, m in hist if p.month == cur.month]
            if same:
                exp = float(np.median(same))
                resid = float(m_cur - exp)
                out["seasonal"] = {"expected": exp, "n": len(same), "residual": resid, "same_direction": bool(exp * m_cur > 0),
                                   "explains_most": bool(exp * m_cur > 0 and abs(exp) >= 0.5 * abs(m_cur)),
                                   "adjusted_z": float(resid / out["noise_sigma"]) if out["noise_sigma"] else None}
    trail = [float(s[p]) for p in comp if p < cur][-6:]
    if len(trail) >= 4 and np.std(trail, ddof=1) > 1e-12:
        out["level"] = {"z": float((cv - np.mean(trail)) / np.std(trail, ddof=1)), "trailing_mean": float(np.mean(trail)), "n": len(trail)}
    if len(comp) >= 12 and budget.time_ok("changepoint search"):
        rng = np.random.default_rng(budget.seed)
        cp = _changepoint(np.array([float(s[p]) for p in comp][-48:]), rng, min(budget.max_permutations, 1000))
        if cp:
            labels = [str(p) for p in comp][-48:]
            cp["period"] = labels[cp["index"]]
            out["changepoint"] = cp
    out["series"] = [{"t": str(p), "v": float(s[p]), "complete": bool(info.loc[p, "complete"])} for p in s.index[-24:]]
    return out


def bh_adjust(p: list[float | None]) -> list[float | None]:
    """Benjamini-Hochberg q-values; entries that could not be tested stay None."""
    idx = [i for i, v in enumerate(p) if v is not None]
    if not idx:
        return list(p)
    order = sorted(idx, key=lambda i: p[i])
    m = len(order)
    q = [None] * len(p)
    prev = 1.0
    for rank, i in reversed(list(enumerate(order, 1))):
        prev = min(prev, p[i] * m / rank)
        q[i] = float(prev)
    return q


def classify(c: dict) -> None:
    pct, z, q = c["measure_value"], c["z"], c["q"]
    big = pct is not None and abs(pct) >= MIN_REL_CHANGE
    if z is None:
        c["status"] = "insufficient_history" if pct is not None and abs(pct) >= 15 else "normal"
        c["severity"] = min(abs(pct or 0), 50) / 50 * 0.5
        return
    sea = c.get("seasonal")
    if abs(z) >= Z_NOTABLE and big and (q is None or q <= Q_MAX):
        # Large for an ordinary month, but the same calendar step moved the same way in earlier years: expected, not alarming.
        expected = bool(sea and sea["n"] >= 2 and sea["explains_most"] and sea["adjusted_z"] is not None and abs(sea["adjusted_z"]) < Z_NOTABLE)
        c["status"] = "expected_seasonal" if expected else "notable"
    elif abs(z) >= 1.5 and big:
        c["status"] = "watch"
    else:
        c["status"] = "normal"
    c["severity"] = float(min(abs(z), 6) / 6 * 0.6 + min(abs(pct or 0), 50) / 50 * 0.4)


def detect_changes(df: pd.DataFrame, budget: Budget, grain: str | None = None, only: str | None = None) -> tuple[list[dict], pd.DataFrame, dict, dict]:
    """-> (changes ranked by severity, prepared frame, roles, scan info). `only` restricts to one KPI key."""
    d, roles = prepare_frame(df)
    date = roles["date"]
    if not date or not pd.api.types.is_datetime64_any_dtype(d[date]) or d[date].notna().sum() < 2:
        return [], d, roles, {"error": "needs_date", "message": "Autonomous root cause analysis needs a date column to compare periods."}
    dd = d.dropna(subset=[date])
    grain = grain or _grain(dd, date)
    per = dd[date].dt.to_period(GRAIN_FREQ[grain])
    info = period_table(dd, date, grain)
    cands = kpi_candidates(dd, roles, budget.max_candidates)
    if only:
        cands = [c for c in cands if c.key == only] or cands
    changes: list[dict] = []
    for k in cands:
        if not budget.time_ok(f"scan of {k.label}"):
            break
        budget.used["kpis_scanned"] += 1
        c = analyze_kpi(dd, k, per, info, grain, budget)
        if c:
            changes.append(c)
    for c, q in zip(changes, bh_adjust([c["p"] for c in changes]), strict=True):
        c["q"] = q
        classify(c)
    changes.sort(key=lambda c: (-{"notable": 2, "watch": 1}.get(c["status"], 0), -c["severity"]))
    scan = {"grain": grain, "date_column": date, "periods": int(len(info)), "complete_periods": int(info["complete"].sum()), "kpis": [k.key for k in cands]}
    return changes, dd, roles, scan | {"_info": info, "_per": per, "_kpis": {k.key: k for k in cands}}
