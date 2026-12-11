"""Stage 2: test explanations for one KPI change.

Every test returns a hypothesis dict with the same shape. `evidence_level` states what kind of claim it can support:

  accounting   exact arithmetic ("how much of the change sits here")       not a statement about why
  data_check   a direct test on the rows (one-off orders, missing days)    not a statement about why
  statistical  unusual compared with normal variation                       a pattern, not an explanation
  association  two measures move together                                   never causation

Numbers that appear in findings are registered as facts and re-executed with SQL later (see engine.verify)."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import stats as sps

from backend.app.analytics.facts import FactBook, eq_cond, labels, period_cond, q
from backend.app.analytics.rca import language as L
from backend.app.analytics.rca.budget import Budget
from backend.app.analytics.rca.detect import NOISE_FLOOR, RECORDS, Kpi, bh_adjust, humanize, kpi_series, robust_z
from backend.app.analytics.root_cause import GRAIN_FREQ as GRAIN_FREQ_MAP
from backend.app.analytics.utils import is_code_column

TOP_ROWS = 5            # largest individual rows examined by the one-off test
TOP_GROUPS = 3          # movers kept per dimension
MATERIAL = 25.0         # percent of the total change that makes a segment "material"
MIN_LIFT = 1.5          # share of the change must be at least this multiple of its share of the base


@dataclass
class Inv:
    """Everything one investigation needs; built once per KPI change."""
    d: pd.DataFrame
    roles: dict
    date: str
    grain: str
    kpi: Kpi
    cur: pd.Period
    prev: pd.Period
    table: str
    fb: FactBook
    budget: Budget
    per: pd.Series
    info: pd.DataFrame
    dims: list[str]
    kf: dict = field(default_factory=dict)       # fact ids of the KPI itself: previous, current, change, % change
    mode: str = "standard"
    notes: list[str] = field(default_factory=list)

    def f(self, p: pd.Period) -> pd.DataFrame:
        return self.d[self.per == p]

    @property
    def scale(self) -> float:
        return 100.0 if (self.kpi.kind == "ratio" and self.kpi.unit == "pct") else 1.0

    def kval(self, f: pd.DataFrame) -> float:
        k = self.kpi
        if k.kind == "additive":
            return float(f[k.num].sum())
        den = float(f[k.den].sum())
        return float(f[k.num].sum()) / den * self.scale if den else float("nan")

    @property
    def unit(self) -> str:
        return "pp" if self.scale == 100.0 else self.kpi.unit

    def sql_total(self, p: pd.Period, col: str, extra: str = "", agg: str = "SUM") -> str:
        cond = period_cond(self.date, self.grain, str(p.start_time.date())) + extra
        expr = "COUNT(*)" if agg == "COUNT" else f"COALESCE({agg}({q(col)}), 0)"
        return f"SELECT {expr} FROM {self.table} WHERE {cond}"


def _hyp(inv: Inv, hid: str, kind: str, level: str, title: str, **kw) -> dict:
    base = {"id": hid, "kind": kind, "evidence_level": level, "title": title, "verdict": "inconclusive", "effect": None, "share_pct": None, "strength": None,
            "tests": [], "robustness": [], "facts": [], "summary": "", "caveats": [], "confirm": [], "data": {"rows_current": None, "rows_previous": None}, "dimension": None}
    base.update(kw)
    return base


def _share(effect: float | None, total: float) -> float | None:
    return None if effect is None or not total else effect / total * 100


def _same_sign(a: float, b: float) -> bool:
    return a * b > 0


# --------------------------------------------------------------------------------------------------- 1. segments
def _group_changes(inv: Inv, dim: str) -> pd.DataFrame | None:
    """Per group: previous value, current value and its exact contribution to the KPI change (units of the KPI)."""
    d, k = inv.d, inv.kpi
    both = d[inv.per.isin([inv.cur, inv.prev])]
    lab = labels(both[dim])
    if lab.nunique() > inv.budget.max_group_cardinality or lab.nunique() < 2:
        return None
    p = inv.per[both.index]
    if k.kind == "additive":
        g = both.groupby([lab, p], observed=True)[k.num].sum().unstack(fill_value=0.0).reindex(columns=[inv.prev, inv.cur], fill_value=0.0)
        g.columns = ["prev", "cur"]
        g["effect"] = g["cur"] - g["prev"]
        return g
    n = both.groupby([lab, p], observed=True)[k.num].sum().unstack(fill_value=0.0).reindex(columns=[inv.prev, inv.cur], fill_value=0.0)
    dn = both.groupby([lab, p], observed=True)[k.den].sum().unstack(fill_value=0.0).reindex(columns=[inv.prev, inv.cur], fill_value=0.0)
    n0, n1, d0, d1 = n[inv.prev], n[inv.cur], dn[inv.prev], dn[inv.cur]
    D0, D1, R0 = d0.sum(), d1.sum(), n0.sum() / d0.sum() if d0.sum() else np.nan
    w0, w1 = d0 / D0, d1 / D1
    r0 = (n0 / d0.where(d0 != 0))
    r1 = (n1 / d1.where(d1 != 0))
    r0f, r1f = r0.fillna(r1), r1.fillna(r0)               # a group absent in one period has no rate change of its own
    mix = (w1 - w0) * (r0f - R0) * inv.scale
    rate = w1 * (r1f - r0f) * inv.scale
    g = pd.DataFrame({"prev": r0f * inv.scale, "cur": r1f * inv.scale, "mix": mix, "rate": rate, "effect": mix + rate, "w0": w0, "w1": w1, "n0": n0, "n1": n1, "d0": d0, "d1": d1})
    return g.fillna(0.0)


def _seg_series(inv: Inv, dim: str, group: str) -> list[float]:
    """Period-to-period changes of this group's own KPI over complete periods before the current one (its normal behaviour)."""
    d, k = inv.d, inv.kpi
    sub = d[labels(d[dim]) == group]
    s = kpi_series(sub, k, inv.per[sub.index]).sort_index()
    comp = {p for p in s.index if p in inv.info.index and bool(inv.info.loc[p, "complete"])}
    out = []
    for p in sorted(comp):
        if p < inv.cur and (p - 1) in comp:
            a, b = float(s[p - 1]), float(s[p])
            if k.kind == "ratio" and k.unit == "pct":
                out.append((b - a) * 100)
            elif a:
                out.append((b - a) / abs(a) * 100)
    return out


def _halves(inv: Inv, dim: str, group: str) -> tuple[float, float] | None:
    """The group's effect in the first and second half of the period, so a one-week event cannot masquerade as a month-long shift."""
    k = inv.kpi
    if k.kind != "additive":
        return None
    res = []
    for half in (0, 1):
        vals = []
        for p in (inv.prev, inv.cur):
            f = inv.f(p)
            f = f[labels(f[dim]) == group]
            mid = p.start_time + (p.end_time - p.start_time) / 2
            f = f[f[inv.date] <= mid] if half == 0 else f[f[inv.date] > mid]
            vals.append(float(f[k.num].sum()))
        res.append(vals[1] - vals[0])
    return res[0], res[1]


def _trail_mean(inv: Inv, dim: str, group: str, n: int = 3) -> tuple[float, float] | None:
    """(group mean, total mean) over the n periods before the current one: an alternative baseline to 'last period'."""
    d, k = inv.d, inv.kpi
    if k.kind != "additive":
        return None
    ps = [inv.cur - i for i in range(1, n + 1)]
    if not all(p in inv.info.index and bool(inv.info.loc[p, "complete"]) for p in ps):
        return None
    sub = d[inv.per.isin(ps)]
    return (float(sub[labels(sub[dim]) == group][k.num].sum() / n), float(sub[k.num].sum() / n))


def h_segments(inv: Inv, total: float) -> tuple[list[dict], list[dict], dict]:
    """Where did the change happen? Exact contributions per segment, each tested against that segment's own normal variation
    and re-checked under an alternative baseline, with the largest rows removed, and in each half of the period."""
    out: list[dict] = []
    reconcile: list[dict] = []
    tables: dict[str, list[dict]] = {}
    k = inv.kpi
    used = 0
    skipped_high = 0
    for dim in inv.dims:
        if used >= inv.budget.max_dimensions or not inv.budget.time_ok(f"segments of {dim}"):
            break
        g = _group_changes(inv, dim)
        if g is None:
            skipped_high += 1
            continue
        used += 1
        inv.budget.used["dimensions"] += 1
        reconcile.append({"check": f"{dim}: segment effects add up to the total change", "passed": bool(abs(g["effect"].sum() - total) <= 1e-6 * max(1.0, abs(total)))})
        g = g.reindex(g["effect"].abs().sort_values(ascending=False).index)
        tables[dim] = _table(g, total, k)
        moved_with = float((np.sign(g["effect"]) == np.sign(total)).mean()) if total else 0.0
        if k.kind == "ratio":   # a segment present in only one period has no rate to compare, so it cannot be split into rate and mix
            g = g[(g["d0"] > 0) & (g["d1"] > 0)]
        for rank, (name, row) in enumerate(g.head(TOP_GROUPS).iterrows()):
            if not inv.budget.spend("hypotheses"):
                return out, reconcile, tables
            eff = float(row["effect"])
            sh = _share(eff, total)
            hid = f"S-{dim}-{rank + 1}"
            facts = _segment_facts(inv, dim, str(name), row, total, key=rank < 2)
            hist = _seg_series(inv, dim, str(name))
            tests = []
            if len(hist) >= 6:
                cur_m = (row["cur"] - row["prev"]) if (k.kind == "ratio" and k.unit == "pct") else ((row["cur"] - row["prev"]) / abs(row["prev"]) * 100 if row["prev"] else None)
                if cur_m is not None and np.isfinite(cur_m):
                    z, p, sg, med = robust_z(hist, float(cur_m), NOISE_FLOOR["pp" if inv.scale == 100.0 else "pct"])
                    tests.append({"name": "Is this segment's own change unusual for it?", "stat": z, "p": p, "detail": f"change {cur_m:+.1f}{'pp' if inv.scale == 100.0 else '%'} vs its typical {med:+.1f} (normal swing about {sg:.1f})", "kind": "z"})
            rob = _segment_robustness(inv, dim, str(name), eff)
            n1 = int((labels(inv.f(inv.cur)[dim]) == str(name)).sum())
            n0 = int((labels(inv.f(inv.prev)[dim]) == str(name)).sum())
            lift, base_share = _lift(inv, row, sh)
            big = sh is not None and abs(sh) >= MATERIAL
            # a segment that moves in proportion to its size is not a finding: it must hold clearly more of the change than of the base
            verdict = ("supported" if big and (lift is None or lift >= MIN_LIFT) else "inconclusive" if sh is not None and abs(sh) >= 10 else "not_supported")
            title = f"{humanize(dim).capitalize()} “{name}”"
            summ = L.phrase("accounting", title, amount=_fmt_amount(inv, eff), share=f"{abs(sh):.0f}%" if sh is not None else "")
            if base_share is not None and sh is not None:
                summ += f" It makes up {base_share:.0f}% of the base" + (" so this is roughly in proportion to its size." if lift is not None and lift < MIN_LIFT else ", so it holds a disproportionate share of the change.")
            if tests and abs(tests[0]["stat"]) >= 2.5:
                summ += " That is unusual compared with this segment's normal variation."
            elif tests:
                summ += " That is within this segment's normal variation."
            out.append(_hyp(inv, hid, "segment", "accounting", title, dimension=dim, group=str(name), effect=eff, share_pct=sh, lift=lift, base_share_pct=base_share, verdict=verdict, tests=tests, robustness=rob, facts=facts,
                            data={"rows_current": n1, "rows_previous": n0}, summary=summ, moved_with_total_pct=moved_with * 100,
                            caveats=["This shows where the change sits in your data. It does not show why this segment moved."],
                            confirm=[f"Compare {title.lower()} with the same period a year ago, if you have it.", "Check what changed there: pricing, stock, staffing, campaigns, or how orders are recorded."]))
    if skipped_high:
        inv.budget.note(f"{skipped_high} dimension(s) skipped: too many distinct values to explain a change")
    return out, reconcile, tables


def adjust_segment_q(segs: list[dict]) -> None:
    """Many segments are tried at once, so some will look unusual by chance. Benjamini-Hochberg across all of them gives each a q-value."""
    tests = [t for s in segs for t in s["tests"] if t.get("p") is not None]
    for t, qv in zip(tests, bh_adjust([t["p"] for t in tests]), strict=True):
        t["q"] = qv
        t["detail"] += f"; adjusted for {len(tests)} segments tried (q={qv:.2f})"


def _table(g: pd.DataFrame, total: float, k: Kpi) -> list[dict]:
    """Top movers for the interactive breakdown, plus one 'Other' row so the effects always add up to the total change."""
    rows = [{"group": str(n), "previous": float(r["prev"]), "current": float(r["cur"]), "effect": float(r["effect"]), "share_pct": _share(float(r["effect"]), total)} for n, r in g.head(10).iterrows()]
    rest = g.iloc[10:]
    if len(rest):
        rows.append({"group": f"Other ({len(rest)} more)", "previous": float(rest["prev"].sum()) if k.kind == "additive" else None, "current": float(rest["cur"].sum()) if k.kind == "additive" else None,
                     "effect": float(rest["effect"].sum()), "share_pct": _share(float(rest["effect"].sum()), total)})
    return rows


def _lift(inv: Inv, row: pd.Series, share: float | None) -> tuple[float | None, float | None]:
    """(share of change / share of base, share of base in %). >1 means the segment moved more than its size alone would suggest."""
    if share is None:
        return None, None
    if inv.kpi.kind == "additive":
        tot = float(inv.f(inv.prev)[inv.kpi.num].sum())
        base = float(row["prev"]) / tot * 100 if tot > 0 else None
    else:
        base = float(row["w1"]) * 100
    if base is None or base <= 0:
        return None, base
    return abs(share) / base, base


def _segment_robustness(inv: Inv, dim: str, group: str, eff: float) -> list[dict]:
    rob = []
    k = inv.kpi
    tm = _trail_mean(inv, dim, group)
    if tm is not None:
        cur_g = float(inv.f(inv.cur)[labels(inv.f(inv.cur)[dim]) == group][k.num].sum())
        alt = cur_g - tm[0]
        ok = _same_sign(alt, eff) and abs(alt) >= 0.5 * abs(eff)
        rob.append({"check": "Holds against the average of the previous 3 periods, not just the last one", "passed": bool(ok), "detail": f"effect vs 3-period average: {alt:+,.0f} (vs {eff:+,.0f})"})
    if k.kind == "additive" and k.num != RECORDS:
        c, pv = inv.f(inv.cur), inv.f(inv.prev)
        drop_c, drop_p = c[k.num].abs().nlargest(TOP_ROWS).index, pv[k.num].abs().nlargest(TOP_ROWS).index
        c2, p2 = c.drop(drop_c), pv.drop(drop_p)
        alt = float(c2[labels(c2[dim]) == group][k.num].sum() - p2[labels(p2[dim]) == group][k.num].sum())
        ok = _same_sign(alt, eff) and abs(alt) >= 0.5 * abs(eff)
        rob.append({"check": f"Holds after removing the {TOP_ROWS} largest rows in each period", "passed": bool(ok), "detail": f"effect without them: {alt:+,.0f}"})
    if k.kind == "ratio":
        rob.extend(_ratio_robustness(inv, dim, group, eff))
    h = _halves(inv, dim, group)
    if h is not None:
        ok = _same_sign(h[0], eff) and _same_sign(h[1], eff)
        rob.append({"check": "Present in both halves of the period (not a one-week event)", "passed": bool(ok), "detail": f"first half {h[0]:+,.0f}, second half {h[1]:+,.0f}"})
    return rob


def _ratio_robustness(inv: Inv, dim: str, group: str, eff: float) -> list[dict]:
    """For a ratio KPI: does the segment's own rate move the same way against an alternative baseline and in both halves of the period?"""
    k = inv.kpi
    rob = []
    sub = inv.d[labels(inv.d[dim]) == group]
    rate = lambda f: (f[k.num].sum() / f[k.den].sum()) if f[k.den].sum() else np.nan  # noqa: E731
    cur_r, prev_r = rate(sub[inv.per[sub.index] == inv.cur]), rate(sub[inv.per[sub.index] == inv.prev])
    ps = [inv.cur - i for i in range(1, 4)]
    if all(p in inv.info.index and bool(inv.info.loc[p, "complete"]) for p in ps):
        base = rate(sub[inv.per[sub.index].isin(ps)])
        ok = np.isfinite(base) and np.isfinite(cur_r) and np.isfinite(prev_r) and _same_sign(cur_r - base, cur_r - prev_r)
        rob.append({"check": "Segment rate moves the same way against the previous-3-period average", "passed": bool(ok), "detail": f"{(cur_r - base) * inv.scale:+.2f} vs 3-period average, {(cur_r - prev_r) * inv.scale:+.2f} vs last period"})
    halves = []
    for half in (0, 1):
        vals = []
        for p in (inv.prev, inv.cur):
            f = sub[inv.per[sub.index] == p]
            mid = p.start_time + (p.end_time - p.start_time) / 2
            f = f[f[inv.date] <= mid] if half == 0 else f[f[inv.date] > mid]
            vals.append(rate(f))
        halves.append(vals[1] - vals[0])
    if all(np.isfinite(h) for h in halves) and np.isfinite(cur_r - prev_r):
        rob.append({"check": "Segment rate moves the same way in both halves of the period", "passed": bool(all(_same_sign(h, cur_r - prev_r) for h in halves)),
                    "detail": f"first half {halves[0] * inv.scale:+.2f}, second half {halves[1] * inv.scale:+.2f}"})
    return rob


def _fmt_amount(inv: Inv, v: float) -> str:
    from backend.app.analytics.utils import fmtnum

    mode = "inr" if inv.mode == "inr" else ("indian" if inv.mode == "indian" else "standard")
    unit = "pp" if inv.scale == 100.0 else ""
    body = fmtnum(abs(v), mode if unit == "" else "standard", 0 if abs(v) >= 100 or float(v).is_integer() else 1 if unit else 2)
    return f"{'+' if v >= 0 else '-'}{body}{' pp' if unit else ''}"


def _segment_facts(inv: Inv, dim: str, group: str, row: pd.Series, total: float, key: bool) -> list[str]:
    """Numbers behind a segment finding, re-computable with SQL."""
    fb, k = inv.fb, inv.kpi
    cond = " AND " + eq_cond(dim, group)
    if k.kind == "additive":
        a1 = fb.base(f"{k.label} in {inv.cur}, {dim} = {group}", float(row["cur"]), inv.sql_total(inv.cur, k.num, cond), "currency" if k.unit != "count" else "count", key=key)
        a0 = fb.base(f"{k.label} in {inv.prev}, {dim} = {group}", float(row["prev"]), inv.sql_total(inv.prev, k.num, cond), "currency" if k.unit != "count" else "count", key=key)
        dd = fb.derived(f"Change in {k.label}, {dim} = {group}", "diff", [a1, a0], "currency" if k.unit != "count" else "count", key=key)
        sh = fb.derived(f"Share of the total change, {dim} = {group}", "share", [dd, inv.kf["delta"]], "pct", key=key)
        return [a0, a1, dd, sh]
    # ratio KPI: numerator and denominator of the group and of the whole, then centred mix + rate effects
    unit = "pct"
    nums = {}
    for tag, p in (("0", inv.prev), ("1", inv.cur)):
        nums[f"N{tag}"] = fb.base(f"{humanize(k.num)} in {p}, {dim} = {group}", float(row[f"n{tag}"]), inv.sql_total(p, k.num, cond), "currency", key=key)
        nums[f"D{tag}"] = fb.base(f"{humanize(k.den)} in {p}, {dim} = {group}", float(row[f"d{tag}"]), inv.sql_total(p, k.den, cond), "currency", key=key)
        nums[f"NT{tag}"] = fb.base(f"{humanize(k.num)} in {p}", float(inv.f(p)[k.num].sum()), inv.sql_total(p, k.num), "currency", key=key)
        nums[f"DT{tag}"] = fb.base(f"{humanize(k.den)} in {p}", float(inv.f(p)[k.den].sum()), inv.sql_total(p, k.den), "currency", key=key)
    w0 = fb.derived("Share of base in previous period", "ratio", [nums["D0"], nums["DT0"]], unit, key=False)
    w1 = fb.derived("Share of base in current period", "ratio", [nums["D1"], nums["DT1"]], unit, key=False)
    r0 = fb.derived("Segment rate, previous", "ratio", [nums["N0"], nums["D0"]], unit, key=False)
    r1 = fb.derived("Segment rate, current", "ratio", [nums["N1"], nums["D1"]], unit, key=False)
    big0 = fb.derived("Overall rate, previous", "ratio", [nums["NT0"], nums["DT0"]], unit, key=False)
    dw = fb.derived("Change in share", "diff", [w1, w0], unit, key=False)
    dr = fb.derived("Change in segment rate", "diff", [r1, r0], unit, key=False)
    cen = fb.derived("Previous segment rate vs overall", "diff", [r0, big0], unit, key=False)
    mixf = fb.derived("Mix effect", "mul", [dw, cen], unit, key=False)
    ratef = fb.derived("Rate effect", "mul", [w1, dr], unit, key=False)
    tot = fb.derived("Effect of this segment", "sum", [mixf, ratef], unit, key=key)
    eff = fb.derived("Effect of this segment (display units)", "scale", [tot], "number", key=key, extra=[inv.scale])
    sh = fb.derived(f"Share of the total change, {dim} = {group}", "share", [eff, inv.kf["delta"]], "pct", key=key)
    return [eff, sh]


# --------------------------------------------------------------------------------------------------- 2. structure of the change
def h_breadth(inv: Inv, segs: list[dict], total: float) -> list[dict]:
    """Concentrated in a few segments or spread across most of them? (Accounting on the segment results.)"""
    out = []
    by_dim: dict[str, list[dict]] = {}
    for s in segs:
        by_dim.setdefault(s["dimension"], []).append(s)
    best = None
    for dim, items in by_dim.items():
        top = max(items, key=lambda s: abs(s["share_pct"] or 0))
        if best is None or abs(top["share_pct"] or 0) > abs(best["share_pct"] or 0):
            best = top
    if best is None or not inv.budget.spend("hypotheses"):
        return out
    share = abs(best["share_pct"] or 0)
    moved = best.get("moved_with_total_pct", 0)
    if share >= 50:
        verdict, text = "supported", f"The change is concentrated: {humanize(best['dimension'])} “{best['group']}” alone accounts for {share:.0f}% of it."
    elif moved >= 70 and share < 35:
        verdict, text = "supported", f"The change is broad-based: about {moved:.0f}% of {humanize(best['dimension'])} values moved in the same direction and none dominates (largest {share:.0f}%)."
    else:
        verdict, text = "inconclusive", f"The change is neither clearly concentrated nor clearly broad-based (largest {humanize(best['dimension'])} share {share:.0f}%)."
    out.append(_hyp(inv, "B-1", "breadth", "accounting", "Is the change concentrated or broad-based?", verdict=verdict, effect=None, share_pct=share, summary=text, facts=list(best["facts"]),
                    robustness=list(best["robustness"]), data=best["data"], dimension=best["dimension"],
                    caveats=["Describes how the change is spread, not what produced it."], confirm=["If concentrated, start with that segment; if broad-based, look for something that affects the whole business (season, price list, tracking)."]))
    return out


# --------------------------------------------------------------------------------------------------- 3. one-off rows
def h_outliers(inv: Inv, total: float) -> list[dict]:
    k = inv.kpi
    if k.kind != "additive" or k.num == RECORDS or not inv.budget.spend("hypotheses"):
        return []
    c, p = inv.f(inv.cur), inv.f(inv.prev)
    if len(c) < 15 or len(p) < 15:
        return []
    ic, ip = c[k.num].abs().nlargest(TOP_ROWS).index, p[k.num].abs().nlargest(TOP_ROWS).index
    top_c, top_p = float(c.loc[ic, k.num].sum()), float(p.loc[ip, k.num].sum())
    robust = (float(c[k.num].sum()) - top_c) - (float(p[k.num].sum()) - top_p)
    fb = inv.fb
    unit = "currency" if k.unit != "count" else "count"

    def topsql(per: pd.Period) -> str:
        cond = period_cond(inv.date, inv.grain, str(per.start_time.date()))
        return f"SELECT COALESCE(SUM(v), 0) FROM (SELECT {q(k.num)} AS v FROM {inv.table} WHERE {cond} AND {q(k.num)} IS NOT NULL ORDER BY ABS({q(k.num)}) DESC LIMIT {TOP_ROWS})"
    t1 = fb.base(f"Sum of the {TOP_ROWS} largest {humanize(k.num)} rows in {inv.cur}", top_c, topsql(inv.cur), unit)
    t0 = fb.base(f"Sum of the {TOP_ROWS} largest {humanize(k.num)} rows in {inv.prev}", top_p, topsql(inv.prev), unit)
    r1 = fb.base(f"{k.label} in {inv.cur}", float(c[k.num].sum()), inv.sql_total(inv.cur, k.num), unit)
    r0 = fb.base(f"{k.label} in {inv.prev}", float(p[k.num].sum()), inv.sql_total(inv.prev, k.num), unit)
    x1 = fb.derived(f"{k.label} in {inv.cur} without the {TOP_ROWS} largest rows", "diff", [r1, t1], unit)
    x0 = fb.derived(f"{k.label} in {inv.prev} without the {TOP_ROWS} largest rows", "diff", [r0, t0], unit)
    rch = fb.derived("Change without the largest rows", "diff", [x1, x0], unit)
    share_removed = (total - robust) / total * 100 if total else None
    if total and (not _same_sign(robust, total) or abs(robust) < 0.5 * abs(total)):
        verdict, text = "supported", f"A large part of the change comes from a handful of individual rows: without the {TOP_ROWS} largest rows per period the change would be {_fmt_amount(inv, robust)} instead of {_fmt_amount(inv, total)}."
    elif total and abs(robust) >= 0.8 * abs(total) and _same_sign(robust, total):
        verdict, text = "not_supported", f"The change is not a one-off: without the {TOP_ROWS} largest rows per period it is still {_fmt_amount(inv, robust)} (vs {_fmt_amount(inv, total)} in total)."
    else:
        verdict, text = "inconclusive", f"The {TOP_ROWS} largest rows account for part of the change (without them: {_fmt_amount(inv, robust)} vs {_fmt_amount(inv, total)})."
    big = c.loc[ic].assign(__p="current")
    return [_hyp(inv, "O-1", "outlier", "data_check", "Are a few unusually large rows responsible for the change?".replace("responsible for", "behind"), verdict=verdict, effect=total - robust,
                 share_pct=share_removed, facts=[t0, t1, rch], summary=text,
                 data={"rows_current": len(c), "rows_previous": len(p)},
                 robustness=[{"check": "Result is not an artefact of a different cut-off", "passed": True, "detail": f"top {TOP_ROWS} per period removed"}],
                 caveats=["Large rows may be genuine and important; they are shown, never deleted.", f"Largest current row: {_fmt_amount(inv, float(big[k.num].abs().max()))}."],
                 confirm=["Confirm the largest orders with the people who handled them (real, duplicated, mis-keyed, one-time?)."])]


# --------------------------------------------------------------------------------------------------- 4. data coverage
def h_coverage(inv: Inv, total: float) -> list[dict]:
    k = inv.kpi
    if k.kind != "additive" or not inv.budget.spend("hypotheses"):
        return []
    dc = int(inv.f(inv.cur)[inv.date].dt.normalize().nunique())
    dp = int(inv.f(inv.prev)[inv.date].dt.normalize().nunique())
    if not dc or not dp:
        return []
    fb = inv.fb
    unit = "currency" if k.unit != "count" else "count"

    def days_sql(p: pd.Period) -> str:
        return f"SELECT COUNT(DISTINCT CAST({q(inv.date)} AS DATE)) FROM {inv.table} WHERE {period_cond(inv.date, inv.grain, str(p.start_time.date()))}"
    cur_v, prev_v = float(inv.f(inv.cur)[k.num].sum()), float(inv.f(inv.prev)[k.num].sum())
    d1 = fb.base(f"Days with data in {inv.cur}", float(dc), days_sql(inv.cur), "count")
    d0 = fb.base(f"Days with data in {inv.prev}", float(dp), days_sql(inv.prev), "count")
    v1 = fb.base(f"{k.label} in {inv.cur}", cur_v, inv.sql_total(inv.cur, k.num), unit)
    v0 = fb.base(f"{k.label} in {inv.prev}", prev_v, inv.sql_total(inv.prev, k.num), unit)
    pd0 = fb.derived(f"{k.label} per active day, {inv.prev}", "ratio", [v0, d0], unit)
    pd1 = fb.derived(f"{k.label} per active day, {inv.cur}", "ratio", [v1, d1], unit)
    dd = fb.derived("Difference in days with data", "diff", [d1, d0], "count")
    days_eff = fb.derived("Effect of having a different number of days with data", "mul", [dd, pd0], unit)
    pdd = fb.derived("Change in per-day value", "diff", [pd1, pd0], unit)
    per_day_eff = fb.derived("Effect of the average per active day", "mul", [d1, pdd], unit)
    de, pe = fb.value(days_eff), fb.value(per_day_eff)
    cov_c, cov_p = dc / max(inv.info.loc[inv.cur, "span"], 1), dp / max(inv.info.loc[inv.prev, "span"], 1)
    share = _share(de, total)
    if share is not None and abs(share) >= MATERIAL and abs(cov_c - cov_p) >= 0.05:
        verdict = "supported"
        text = f"The two periods do not have the same number of days with data ({dc} vs {dp}); that accounts for {abs(share):.0f}% of the change ({_fmt_amount(inv, de)}). The average per active day moved {_fmt_amount(inv, pe)}."
    elif share is not None and abs(share) < 10:
        verdict, text = "not_supported", f"Missing days do not explain the change: both periods have similar coverage ({dc} vs {dp} days with data)."
    else:
        verdict, text = "inconclusive", f"Coverage differs slightly ({dc} vs {dp} days with data) and accounts for {abs(share or 0):.0f}% of the change."
    return [_hyp(inv, "C-1", "coverage", "accounting", "Does the change reflect a different number of days with data?", verdict=verdict, effect=de, share_pct=share, facts=[d0, d1, days_eff, per_day_eff], summary=text,
                 data={"rows_current": len(inv.f(inv.cur)), "rows_previous": len(inv.f(inv.prev)), "coverage_current": cov_c, "coverage_previous": cov_p},
                 robustness=[{"check": "Effects add up to the total change", "passed": bool(abs(de + pe - total) <= 1e-6 * max(1, abs(total))), "detail": f"{de:+,.0f} + {pe:+,.0f} = {total:+,.0f}"}],
                 caveats=["A different number of days is only a data-coverage effect if days are genuinely missing, not if the business was closed."],
                 confirm=["Check whether the missing days are real closures or a data export / ingestion gap."])]


# --------------------------------------------------------------------------------------------------- 5. volume vs price (reused from the existing engine)
def h_volume_price(inv: Inv, rc: dict | None, total: float) -> list[dict]:
    if not rc or not rc.get("drivers") or inv.kpi.num == RECORDS or not inv.budget.spend("hypotheses"):
        return []   # a record count has no price: splitting it into volume and price would be meaningless
    dr = rc["drivers"]
    if dr["kind"] == "count_value":
        return _count_value(inv, dr, total)
    vol, pr = dr["volume_effect"], dr["price_mix_effect"]
    shv, shp = _share(vol, total), _share(pr, total)
    big, other = ("volume", "price and mix") if abs(vol) >= abs(pr) else ("price and mix", "volume")
    lead = max(abs(shv or 0), abs(shp or 0))
    qn = dr.get("quantity") or "records"
    verdict = "supported" if lead >= 60 else "inconclusive"
    text = f"The change splits into volume ({_fmt_amount(inv, vol)}, {abs(shv or 0):.0f}% of the change; {humanize(qn)} {dr['quantity_change_pct']:+.1f}%) and price/mix ({_fmt_amount(inv, pr)}, {abs(shp or 0):.0f}%)."
    if "mix_effect" in dr:
        text += f" Within price/mix, product mix is {_fmt_amount(inv, dr['mix_effect'])} and like-for-like price {_fmt_amount(inv, dr['like_for_like_price_effect'])}."
    return [_hyp(inv, "V-1", "volume_price", "accounting", f"Is it more {big} than {other}?", verdict=verdict, effect=vol if big == "volume" else pr, share_pct=shv if big == "volume" else shp,
                 facts=list(dr["facts"]), summary=text, robustness=[{"check": "Volume, price/mix and unattributed rows add up to the total", "passed": all(c["passed"] for c in rc["reconciliation"]), "detail": "exact reconciliation"}],
                 data={"rows_current": len(inv.f(inv.cur)), "rows_previous": len(inv.f(inv.prev))},
                 caveats=["Price/mix is what is left after volume: it includes price, product mix and discounting together."],
                 confirm=["Look at price lists, discounts and the product mix sold in both periods."])]


def _count_value(inv: Inv, dr: dict, total: float) -> list[dict]:
    """For a quantity-type KPI: number of records x average per record."""
    cnt, val = dr["volume_effect"], dr["price_mix_effect"]
    shc, shv = _share(cnt, total), _share(val, total)
    big_count = abs(cnt) >= abs(val)
    text = (f"The change splits into the number of records ({_fmt_amount(inv, cnt)}, {abs(shc or 0):.0f}% of the change; records {dr['quantity_change_pct']:+.1f}%) "
            f"and the average per record ({_fmt_amount(inv, val)}, {abs(shv or 0):.0f}%).")
    return [_hyp(inv, "V-1", "volume_price", "accounting", f"Is it more {'the number of records' if big_count else 'the average per record'} than {'the average per record' if big_count else 'the number of records'}?",
                 verdict="supported" if max(abs(shc or 0), abs(shv or 0)) >= 60 else "inconclusive", effect=cnt if big_count else val, share_pct=shc if big_count else shv, facts=list(dr["facts"]), summary=text,
                 robustness=[{"check": "The two effects add up to the total", "passed": bool(abs(cnt + val - total) <= 1e-6 * max(1, abs(total))), "detail": "exact reconciliation"}],
                 data={"rows_current": len(inv.f(inv.cur)), "rows_previous": len(inv.f(inv.prev))}, count_leads=big_count,
                 caveats=["An accounting split only: it does not explain why the number of records or the average moved."],
                 confirm=["Check what changed in how many orders were placed and in their typical size."])]


# --------------------------------------------------------------------------------------------------- 6. seasonality
def h_seasonal(inv: Inv, change: dict) -> list[dict]:
    sea = change.get("seasonal")
    if not inv.budget.spend("hypotheses"):
        return []
    if not sea:
        return [_hyp(inv, "Z-1", "seasonal", "statistical", "Is this the normal seasonal pattern?", verdict="inconclusive", summary="There is not enough history (earlier years with the same calendar step) to judge seasonality.",
                     caveats=["Needs at least one earlier year of data for the same months."], confirm=["Add more history, or compare with the same period last year manually."])]
    unit = "pp" if change["measure"] == "pp" else "%"
    if sea["n"] >= 2 and sea["explains_most"] and sea["adjusted_z"] is not None and abs(sea["adjusted_z"]) < 2.5:
        verdict, text = "supported", f"This looks like the normal seasonal step: the same calendar step moved about {sea['expected']:+.1f}{unit} in {sea['n']} earlier year(s), against {change['measure_value']:+.1f}{unit} now."
    elif sea["n"] >= 2 and (not sea["same_direction"] or abs(sea["expected"]) < 0.25 * abs(change["measure_value"])):
        verdict, text = "not_supported", f"Seasonality does not explain this: earlier years moved only {sea['expected']:+.1f}{unit} at this time of year, against {change['measure_value']:+.1f}{unit} now."
    elif sea["n"] >= 2:
        verdict, text = "inconclusive", f"Seasonality explains part of it: earlier years moved {sea['expected']:+.1f}{unit}; the unexplained remainder is {sea['residual']:+.1f}{unit}."
    else:
        verdict, text = "inconclusive", f"Only one earlier year is available: the same step moved {sea['expected']:+.1f}{unit}, which is too little to call it seasonal."
    return [_hyp(inv, "Z-1", "seasonal", "statistical", "Is this the normal seasonal pattern?", verdict=verdict, share_pct=None, strength=abs(sea["adjusted_z"]) if sea["adjusted_z"] is not None else None, summary=text,
                 tests=[{"name": "Seasonal expectation vs actual", "stat": sea["adjusted_z"], "p": None, "detail": f"expected {sea['expected']:+.1f}{unit} (median of {sea['n']} earlier year(s)); actual {change['measure_value']:+.1f}{unit}", "kind": "z"}],
                 data={"rows_current": len(inv.f(inv.cur)), "rows_previous": len(inv.f(inv.prev)), "n_years": sea["n"]},
                 robustness=[{"check": "At least two earlier years agree", "passed": sea["n"] >= 2, "detail": f"{sea['n']} earlier year(s)"}],
                 caveats=["A seasonal match means the change is not unusual for this time of year; it does not tell you what drives the season."],
                 confirm=["Compare with the seasonal plan or last year's explanation for the same swing."])]


# --------------------------------------------------------------------------------------------------- 7. trend break
def h_trend(inv: Inv, change: dict) -> list[dict]:
    series = [x for x in change["series"] if x["complete"]]
    ys = np.array([x["v"] for x in series if x["t"] != str(inv.cur)][-24:], dtype=float)
    if len(ys) < 8 or not inv.budget.spend("hypotheses"):
        return []
    # unit: if the last prior point is `prev`, the current period sits one step after the history
    n = len(ys)
    x = np.arange(n, dtype=float)
    slope, intercept, *_ = sps.linregress(x, ys)
    resid = ys - (intercept + slope * x)
    s = float(np.sqrt(np.sum(resid ** 2) / (n - 2)))
    x0 = float(n)
    se_pred = s * np.sqrt(1 + 1 / n + (x0 - x.mean()) ** 2 / np.sum((x - x.mean()) ** 2))
    pred = float(intercept + slope * x0)
    tcrit = float(sps.t.ppf(0.975, n - 2))
    actual = float(change["current_value"])
    lo, hi = pred - tcrit * se_pred, pred + tcrit * se_pred
    outside = actual < lo or actual > hi
    z = (actual - pred) / se_pred if se_pred > 1e-12 else None
    recheck = np.polyfit(x, ys, 1)   # independent fit (numpy) must agree with scipy's
    ok = bool(abs(recheck[0] - slope) <= 1e-6 * max(1, abs(slope)) and abs(recheck[1] - intercept) <= 1e-6 * max(1, abs(intercept)))
    fmt = (lambda v: f"{v * 100:.1f}%") if (change["kind"] == "ratio" and change["unit"] == "pct") else (lambda v: _fmt_amount(inv, v).lstrip("+"))
    if outside:
        verdict, text = "supported", f"The latest value ({fmt(actual)}) is outside the range the prior trend predicted ({fmt(lo)} to {fmt(hi)}), so it is a break from the existing trend rather than a continuation of it."
    else:
        verdict, text = "not_supported", f"The latest value ({fmt(actual)}) is within the range the prior trend predicted ({fmt(lo)} to {fmt(hi)}): it is consistent with the existing trend."
    return [_hyp(inv, "T-1", "trend", "statistical", "Is this a break from the existing trend?", verdict=verdict, strength=abs(z) if z is not None else None, summary=text,
                 band={"lo": float(lo), "hi": float(hi), "predicted": pred, "period": str(inv.cur)},
                 tests=[{"name": "Prediction-interval test against the prior linear trend", "stat": z, "p": float(2 * sps.t.sf(abs(z), n - 2)) if z is not None else None,
                         "detail": f"trend {slope:+,.3g} per period over {n} periods; 95% range {lo:,.4g} to {hi:,.4g}", "kind": "z"}],
                 robustness=[{"check": "Independent recomputation of the trend line agrees", "passed": ok, "detail": f"slope {slope:+.4g} (numpy {recheck[0]:+.4g})"}],
                 data={"rows_current": len(inv.f(inv.cur)), "rows_previous": len(inv.f(inv.prev)), "n_periods": n},
                 caveats=["A straight-line trend is a simple benchmark; curved or seasonal series can leave it unsuitable."],
                 confirm=["Check whether something structural changed around that time (pricing, product range, channel, tracking)."])]


# --------------------------------------------------------------------------------------------------- 7b. was the baseline itself unusual?
def h_baseline(inv: Inv, change: dict) -> list[dict]:
    """A 'drop' is often a return to normal after an unusually high previous period (or a 'jump' after an unusually low one)."""
    series = {x["t"]: x["v"] for x in change["series"] if x["complete"]}
    before = [v for t, v in series.items() if pd.Period(t, freq=GRAIN_FREQ_MAP[inv.grain]) < inv.prev][-12:]
    if len(before) < 6 or not inv.budget.spend("hypotheses"):
        return []
    med = float(np.median(before))
    floor = max(abs(med) * 0.02, 1e-9)
    z_prev = robust_z(before, series[str(inv.prev)], floor)[0]
    z_cur = robust_z(before, series[str(inv.cur)], floor)[0]
    s = inv.scale if change["kind"] == "ratio" else 1.0
    fmt = (lambda v: f"{v * 100:.1f}%") if (change["kind"] == "ratio" and change["unit"] == "pct") else (lambda v: _fmt_amount(inv, v * s).lstrip("+"))
    recheck = float(pd.Series(before).median())
    ok = bool(abs(recheck - med) <= 1e-9 * max(1, abs(med)))
    if abs(z_prev) >= 3 and abs(z_cur) <= 2:
        verdict = "supported"
        text = (f"The previous period ({inv.prev}) was itself unusual: {fmt(series[str(inv.prev)])} against a typical {fmt(med)}. The current period ({fmt(series[str(inv.cur)])}) is back within its normal range, "
                f"so most of the change is a return to normal rather than a new problem.")
    elif abs(z_cur) >= 3 and abs(z_prev) < 2:
        verdict = "not_supported"
        text = f"The previous period was in its normal range ({fmt(series[str(inv.prev)])} vs typical {fmt(med)}); it is the current period ({fmt(series[str(inv.cur)])}) that is unusual."
    elif abs(z_prev) >= 3 and abs(z_cur) >= 3:
        verdict, text = "inconclusive", f"Both periods are outside the typical range (typical {fmt(med)}), so the baseline is not a stable reference."
    else:
        verdict, text = "not_supported", f"The previous period was within its normal range (typical {fmt(med)}), so the change is not a return to normal."
    return [_hyp(inv, "Q-1", "baseline", "statistical", "Was the previous period itself unusual?", verdict=verdict, strength=abs(z_prev),
                 tests=[{"name": "Is the previous period far from the typical level of the 12 before it?", "stat": z_prev, "p": None, "detail": f"previous period z={z_prev:+.1f}, current period z={z_cur:+.1f} (typical {fmt(med)})", "kind": "z"}],
                 robustness=[{"check": "Independent recomputation of the typical level agrees", "passed": ok, "detail": f"median {med:,.4g}"},
                             {"check": "At least 8 earlier periods", "passed": len(before) >= 8, "detail": f"{len(before)} periods"}],
                 summary=text, data={"rows_current": len(inv.f(inv.cur)), "rows_previous": len(inv.f(inv.prev)), "n_periods": len(before)},
                 caveats=["A normal-range current value does not prove nothing is wrong; it shows the change is mostly relative to an unusual starting point."],
                 confirm=[f"Look at what was special about {inv.prev}: one-off deals, promotions, catch-up deliveries or reporting changes."])]


# --------------------------------------------------------------------------------------------------- 8. associated measures
def h_associations(inv: Inv, change: dict, max_cols: int = 6) -> list[dict]:
    """Which other measures move together with the KPI? Reported as association only: first differences (so shared trends do not
    fake a link), Benjamini-Hochberg across the columns tried, and the column must also have moved unusually in this period."""
    k, d = inv.kpi, inv.d
    # other KPI measures (revenue, cost, profit, quantity) are outcomes of the same activity, not independent factors to test
    skip = {k.num, k.den, RECORDS, inv.date, inv.roles.get("quantity"), inv.roles.get("revenue"), inv.roles.get("cost"), "profit"}
    cols = [c for c in d.columns if pd.api.types.is_numeric_dtype(d[c]) and c not in skip and not is_code_column(c, d[c]) and not str(c).startswith("__")
            and not pd.api.types.is_bool_dtype(d[c]) and d[c].nunique() > 2]
    cols = sorted(cols, key=lambda c: -d[c].notna().mean())[:max_cols]
    if not cols:
        return []
    comp = [p for p in sorted(inv.info.index) if bool(inv.info.loc[p, "complete"]) and p <= inv.cur][-36:]
    if len(comp) < 11:
        return []
    y = kpi_series(d, k, inv.per).reindex(comp)
    rows = []
    for c in cols:
        if not inv.budget.time_ok(f"association with {c}") or not inv.budget.spend("hypotheses"):
            break
        x = d.groupby(inv.per)[c].mean().reindex(comp)
        dy, dx = y.diff().dropna(), x.diff().dropna()
        idx = dy.index.intersection(dx.index)
        if len(idx) < 10 or dx[idx].std() == 0 or dy[idx].std() == 0:
            continue
        rho, p = sps.spearmanr(dx[idx], dy[idx])
        rk = pd.Series(dx[idx].rank().values).corr(pd.Series(dy[idx].rank().values))   # independent check (pandas ranks)
        hist = []
        for pp in comp:
            if pp < inv.cur and (pp - 1) in comp and x[pp - 1]:
                hist.append((x[pp] - x[pp - 1]) / abs(x[pp - 1]) * 100)
        cur_ch = (x[inv.cur] - x[inv.prev]) / abs(x[inv.prev]) * 100 if x[inv.prev] else None
        zc = robust_z(hist, float(cur_ch), NOISE_FLOOR["pct"])[0] if len(hist) >= 6 and cur_ch is not None else None
        rows.append({"col": c, "rho": float(rho), "p": float(p), "n": len(idx), "recheck": float(rk), "cur_change": cur_ch, "z_col": zc, "x_cur": float(x[inv.cur]), "x_prev": float(x[inv.prev])})
    qs = bh_adjust([r["p"] for r in rows])
    out = []
    for r, qv in zip(rows, qs, strict=True):
        r["q"] = qv
        rho, absr = r["rho"], abs(r["rho"])
        strength = "strong" if absr >= 0.7 else "moderate" if absr >= 0.5 else "weak"
        moved = r["z_col"] is not None and abs(r["z_col"]) >= 2
        sharp = r["z_col"] is not None and abs(r["z_col"]) >= 3
        if qv <= 0.10 and absr >= 0.5 and moved:
            verdict = "supported"
        elif sharp and not (qv <= 0.10 and absr >= 0.5):
            verdict = "inconclusive"   # moved sharply in the same period, but earlier history cannot confirm a link: a coincidence to check, not a finding
        elif r["p"] > 0.2 or absr < 0.3:
            verdict = "not_supported"
        else:
            verdict = "inconclusive"
        col = humanize(r["col"])
        fb = inv.fb
        unit = "number"
        m1 = fb.base(f"Average {col} in {inv.cur}", r["x_cur"], f"SELECT COALESCE(AVG({q(r['col'])}), 0) FROM {inv.table} WHERE {period_cond(inv.date, inv.grain, str(inv.cur.start_time.date()))}", unit)
        m0 = fb.base(f"Average {col} in {inv.prev}", r["x_prev"], f"SELECT COALESCE(AVG({q(r['col'])}), 0) FROM {inv.table} WHERE {period_cond(inv.date, inv.grain, str(inv.prev.start_time.date()))}", unit)
        dm = fb.derived(f"Change in average {col}", "diff", [m1, m0], unit)
        direction = "the same direction" if rho > 0 else "opposite directions"
        text = (f"Period to period, {k.label.lower()} and the average {col} tend to move in {direction} ({strength} rank association over {r['n']} periods). "
                f"The average {col} changed {r['cur_change']:+.1f}% this period." if r["cur_change"] is not None else
                f"Period to period, {k.label.lower()} and the average {col} tend to move in {direction} ({strength} association).")
        if sharp and verdict == "inconclusive":
            text = (f"The average {col} changed {r['cur_change']:+.1f}% this period, far outside its normal movement, at the same time as {k.label.lower()} changed. "
                    f"Earlier history is too limited to show whether the two move together, so this is a coincidence worth checking, not a finding.")
        text += " This is an association only; it does not show that one influences the other."
        out.append(_hyp(inv, f"A-{r['col']}", "association", "association", f"Average {col} moves with {k.label.lower()}", verdict=verdict, strength=absr,
                        tests=[{"name": "Spearman rank correlation of period-to-period changes", "stat": rho, "p": r["p"], "q": qv, "detail": f"n={r['n']} periods; q is the false-discovery-adjusted p across {len(rows)} columns tried", "kind": "rho"}],
                        facts=[m0, m1, dm], summary=text, dimension=None, column=r["col"], effect=None, sharp=bool(sharp and verdict == "inconclusive"),
                        robustness=[{"check": "Independent rank correlation agrees", "passed": bool(abs(r["recheck"] - rho) <= 1e-6), "detail": f"{rho:+.3f} vs {r['recheck']:+.3f}"},
                                    {"check": f"{col.capitalize()} also moved unusually in the current period", "passed": bool(moved), "detail": f"z={r['z_col']:+.1f}" if r["z_col"] is not None else "not enough history"}],
                        data={"rows_current": len(inv.f(inv.cur)), "rows_previous": len(inv.f(inv.prev)), "n_periods": r["n"]},
                        caveats=["Association only. A shared trend, a seasonal pattern, or a third factor can produce the same relationship.",
                                 f"Testing {len(rows)} columns makes some chance findings likely; the q-value accounts for that."],
                        confirm=[f"Compare segments or periods with different {col} and similar everything else.", f"If you can, change {col} deliberately in one place (an experiment) and watch {k.label.lower()}."]))
    return out
