"""Business-readable report model.

Turns the technical output of an analysis (agents, discovery, root cause, statistics) plus the dataset into a structure a
non-technical reader can act on: overview, performance, drivers, risks, at most five prioritised actions, and a technical
appendix that keeps every statistic.

Rules this module enforces
* every number shown is computed from the data (or taken from an already verified statement); nothing is invented;
* identifier-like columns (postal codes, ids, row numbers) never become business trends or relationships;
* correlations are described as patterns, never as causes;
* outliers are reported as "unusual", never as something to delete or clip automatically;
* anything that cannot be assessed is said so explicitly.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

import numpy as np
import pandas as pd
from scipy import stats as sps

from backend.app.analytics.discovery import _grain
from backend.app.analytics.roles import detect_roles
from backend.app.analytics.root_cause import _complete, _periods
from backend.app.analytics.utils import infer_types

# ----------------------------------------------------------------------------- formatting


class Fmt:
    """Number text for one report: compact amounts, signed percentages, optional Indian grouping / Rs prefix."""

    def __init__(self, mode: str = "standard"):
        self.mode = mode if mode in ("standard", "indian", "inr") else "standard"

    def num(self, v, dec: int = 1) -> str:
        try:
            v = float(v)
        except (TypeError, ValueError):
            return str(v)
        if v != v:
            return "n/a"
        a, sign = abs(v), "-" if v < 0 else ""
        if self.mode in ("indian", "inr"):
            for lim, div, suf in ((1e7, 1e7, " Cr"), (1e5, 1e5, " L")):
                if a >= lim:
                    return f"{sign}{a / div:.{max(dec, 2)}f}{suf}"
        else:
            for lim, div, suf, dd in ((1e9, 1e9, "B", 2), (1e6, 1e6, "M", 2), (1e4, 1e3, "K", dec)):
                if a >= lim:
                    return f"{sign}{a / div:.{dd}f}{suf}"
        return f"{sign}{a:,.0f}" if a >= 100 or a == int(a) else f"{sign}{a:,.2f}"

    def money(self, v) -> str:
        s = self.num(v)
        if self.mode == "inr":
            return ("-Rs " + s[1:]) if s.startswith("-") else "Rs " + s
        return s

    def pct(self, v: float | None, signed: bool = False, dec: int = 1) -> str:
        if v is None or v != v:
            return "n/a"
        return f"{v:+.{dec}f}%" if signed else f"{v:.{dec}f}%"

    def count(self, v) -> str:
        return f"{int(round(float(v))):,}"


def plabel(p: pd.Period) -> str:
    f = p.freqstr[0]
    if f == "M":
        return p.start_time.strftime("%b %Y")
    if f == "Q":
        return f"Q{p.quarter} {p.year}"
    if f in ("Y", "A"):
        return str(p.year)
    return p.start_time.strftime("%d %b %Y")


def human(col: str) -> str:
    return re.sub(r"[_\s]+", " ", str(col)).strip()


def cap1(text: str) -> str:
    """Capitalise the first letter only ("sales" -> "Sales", "Ship Mode" unchanged)."""
    return text[:1].upper() + text[1:]


# ----------------------------------------------------------------------------- column semantics
_CODE_TOKENS = {"id", "uuid", "guid", "zip", "zipcode", "postal", "postcode", "pin", "pincode", "phone", "mobile", "sku", "index", "row", "serial", "ref", "reference"}
_CODE_LAST = {"code", "no", "num", "number", "key"}


def is_code_column(name: str, s: pd.Series | None = None) -> bool:
    """Identifiers and codes (Postal_Code, Row_ID, Order_Number) are labels: trends and correlations on them are meaningless."""
    toks = [t for t in re.split(r"[^a-z0-9]+", re.sub(r"(?<=[a-z])(?=[A-Z])", "_", str(name)).lower()) if t]
    if any(t in _CODE_TOKENS for t in toks) or (toks and toks[-1] in _CODE_LAST):
        return True
    if s is not None and pd.api.types.is_integer_dtype(s) and s.notna().sum() > 20:
        d = s.dropna().astype("int64")
        if d.abs().min() >= 10_000 and d.astype(str).str.len().nunique() == 1 and d.nunique() < 0.3 * len(d):
            return True  # constant-width integers that repeat: postcodes, store numbers
    return False


_GEO = re.compile(r"region|state|country|market|city|area|zone|territor|province|district", re.I)
_SEG = re.compile(r"categor|segment|department|channel|brand|class|type|group|mode", re.I)
_PROD = re.compile(r"product|item|sku|sub_?categor|service", re.I)
_CUST = re.compile(r"customer|client|account|buyer|member", re.I)
_DISC = re.compile(r"discount|rebate|promo|markdown", re.I)
_PROFIT = re.compile(r"profit|net_income|margin_amount", re.I)


def _rank(col: str) -> int:
    return 0 if _GEO.search(col) else 1 if _SEG.search(col) else 2 if _PROD.search(col) else 3 if _CUST.search(col) else 4


# ----------------------------------------------------------------------------- facts from the data


def _measure_series(df: pd.DataFrame, roles: dict) -> tuple[str | None, pd.Series | None, str | None]:
    """(revenue column, profit series, profit label). Profit comes from a profit column, else revenue - cost on rows with both."""
    nums = [c for c in roles["measures"] if not is_code_column(c, df[c])]
    rev = roles["revenue"] if roles["revenue"] in nums else (nums[0] if nums else None)
    pcol = next((c for c in nums if _PROFIT.search(c) and c != rev), None)
    if pcol:
        return rev, df[pcol], pcol
    if rev and roles["cost"] and roles["cost"] != rev:
        return rev, (df[rev] - df[roles["cost"]]), "profit"
    return rev, None, None


def _group(df: pd.DataFrame, dim: str, rev: str, profit: pd.Series | None) -> pd.DataFrame:
    g = pd.DataFrame({"k": df[dim].astype("string").str.strip(), "rev": df[rev], **({"pro": profit} if profit is not None else {})}).dropna(subset=["k"])
    out = g.groupby("k", sort=False).agg(revenue=("rev", "sum"), n=("rev", "size"), **({"profit": ("pro", "sum")} if profit is not None else {}))
    return out.sort_values("revenue", ascending=False)


def _candidate_dims(df: pd.DataFrame, roles: dict) -> list[str]:
    dims = [d for d in roles["dimensions"] if not is_code_column(d, df[d])]
    extra = [c for c in df.columns if c not in dims and not pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_datetime64_any_dtype(df[c])
             and (_PROD.search(c) or _CUST.search(c)) and 2 < df[c].nunique() <= 3000 and not is_code_column(c, df[c])]
    return sorted(dims + extra, key=lambda c: (_rank(c), df[c].nunique()))


def compute_facts(df: pd.DataFrame, fmt: Fmt) -> dict:
    """Everything the business sections say, computed straight from the rows."""
    df = infer_types(df)
    roles = detect_roles(df)
    rev, profit, plab = _measure_series(df, roles)
    f: dict = {"rows": len(df), "cols": df.shape[1], "roles": roles, "revenue_col": rev, "metric": cap1(human(rev)) if rev else None, "profit_label": plab,
               "has_profit": profit is not None, "notes": []}
    if rev is None:
        f["notes"].append("No numeric sales or amount column was found, so financial performance cannot be assessed.")
        return f
    r = df[rev]
    f["total"] = float(r.sum())
    if profit is not None:
        both = r.notna() & profit.notna()
        f["profit_total"] = float(profit[both].sum())
        f["profit_rev"] = float(r[both].sum())
        f["margin"] = f["profit_total"] / f["profit_rev"] * 100 if f["profit_rev"] else None
        if not both.all():
            f["notes"].append(f"Profit is based on the {int(both.sum()):,} of {len(df):,} rows that have both revenue and cost or profit.")

    # ---- time
    date = roles["date"]
    f["date"], f["grain"], f["growth"], f["trend"], f["series"] = date, None, None, None, []
    if date and df[date].notna().sum() > 1:
        d = df.dropna(subset=[date])
        grain = _grain(d, date)
        per = _periods(d, date, grain)
        f["grain"], f["range"] = grain, (d[date].min(), d[date].max())
        by = d.groupby(per)[rev].sum()
        pby = (profit.loc[d.index].groupby(per).sum() if profit is not None else None)
        avail = sorted(by.index)
        f["series"] = [{"p": plabel(p), "revenue": float(by[p]), "profit": float(pby[p]) if pby is not None else None, "complete": _complete(d, date, grain, p)} for p in avail]
        if len(avail) >= 2:
            cur = avail[-1] if _complete(d, date, grain, avail[-1]) or len(avail) < 3 else avail[-2]
            prev = cur - 1 if (cur - 1) in set(avail) else None
            if prev is not None:
                c, p0 = float(by[cur]), float(by[prev])
                f["growth"] = {"cur": plabel(cur), "prev": plabel(prev), "cur_val": c, "prev_val": p0, "pct": (c - p0) / abs(p0) * 100 if p0 else None, "grain": grain,
                               "cur_p": cur, "prev_p": prev}
                if grain == "month" and (cur - 12) in set(avail) and (prev - 12) in set(avail) and by[prev - 12]:
                    f["growth"]["year_ago_pct"] = (float(by[cur - 12]) - float(by[prev - 12])) / abs(float(by[prev - 12])) * 100
        full = [x for x in f["series"] if x["complete"]]
        if len(full) >= 6:
            y = np.array([x["revenue"] for x in full])
            rho, p = sps.spearmanr(np.arange(len(y)), y)
            third = max(2, len(y) // 3)
            a0, a1 = y[:third].mean(), y[-third:].mean()
            f["trend"] = {"direction": "up" if rho > 0.3 and p < 0.05 else "down" if rho < -0.3 and p < 0.05 else "flat", "rho": float(rho), "p": float(p),
                          "pct": float((a1 - a0) / abs(a0) * 100) if a0 else None, "n": len(y)}
    else:
        f["notes"].append("There is no usable date column, so trends over time and growth cannot be assessed.")

    # ---- performance by dimension
    f["dims"] = []
    for dim in _candidate_dims(df, roles)[:8]:
        g = _group(df, dim, rev, profit)
        if len(g) < 2 or g["revenue"].sum() == 0:
            continue
        tot = float(g["revenue"].sum())
        item = {"dim": dim, "label": cap1(human(dim)), "n": len(g), "rank": _rank(dim), "top_share": float(g["revenue"].iloc[0] / tot * 100), "rows": g}
        if profit is not None:
            lose = g[g["profit"] < 0].sort_values("profit")
            item.update(losers=lose, loss_total=float(-lose["profit"].sum()) if len(lose) else 0.0)
        f["dims"].append(item)

    # ---- discounts vs profit
    f["discount"] = None
    dcol = next((c for c in roles["measures"] if _DISC.search(c) and not is_code_column(c, df[c])), None)
    if dcol is not None and profit is not None:
        d = pd.DataFrame({"d": df[dcol], "p": profit}).dropna()
        pos = d[d["d"] > 0]
        if len(pos) >= 60 and (d["d"] == 0).sum() >= 30:
            cut = float(pos["d"].median())
            none, low, high = d[d["d"] == 0], pos[pos["d"] <= cut], pos[pos["d"] > cut]
            if len(high) >= 30 and len(low) >= 30:
                f["discount"] = {"col": dcol, "cut": cut, "none": (len(none), float(none["p"].mean())), "low": (len(low), float(low["p"].mean())),
                                 "high": (len(high), float(high["p"].mean())), "high_total": float(high["p"].sum())}

    # ---- unusual transactions (kept as real rows; never clipped)
    f["unusual"] = []
    for label, s, side in ((f["metric"], r, "high"), (human(plab) if plab else None, profit, "low")):
        if s is None or label is None:
            continue
        x = s.dropna()
        if len(x) < 30:
            continue
        q1, q3 = x.quantile(.25), x.quantile(.75)
        iqr = q3 - q1
        if iqr <= 0:
            continue
        mask = x > q3 + 3 * iqr if side == "high" else x < q1 - 3 * iqr
        if mask.any():
            sel = x[mask]
            f["unusual"].append({"label": label, "side": side, "count": int(mask.sum()), "pct_rows": float(mask.mean() * 100), "sum": float(sel.sum()),
                                 "share": float(sel.sum() / x.sum() * 100) if x.sum() and side == "high" else None, "extreme": float(sel.max() if side == "high" else sel.min()),
                                 "top": [(int(i), float(v)) for i, v in (sel.nlargest(5) if side == "high" else sel.nsmallest(5)).items()]})
    f["fmt_mode"] = fmt.mode
    return f


def robust_anomalies(df: pd.DataFrame, cols: Iterable[str], top: int = 5) -> list[dict]:
    """Anomaly records for the technical appendix, using the same rule as the analysis engine: median/MAD robust z-score above 3.5,
    or, when more than half the values are identical (MAD = 0), a standard z-score above 3."""
    out = []
    for c in cols:
        if c not in df.columns or not pd.api.types.is_numeric_dtype(df[c]):
            continue
        x = df[c].dropna()
        if len(x) < 10 or x.std() == 0:
            continue
        med = x.median()
        mad = (x - med).abs().median()
        score, limit = ((0.6745 * (x - med) / mad), 3.5) if mad else (((x - x.mean()) / x.std()), 3.0)
        bad = score[score.abs() > limit]
        if len(bad):
            out.append({"column": c, "count": int(len(bad)), "pct": float(len(bad) / len(x) * 100), "median": float(med), "method": "robust z" if mad else "z-score",
                        "examples": [(int(i), float(x[i]), float(score[i])) for i in bad.abs().nlargest(top).index]})
    return out


# ----------------------------------------------------------------------------- parsing the engine's statistical sentences
_CORR = re.compile(r"^(?P<a>.+?) and (?P<b>.+?) show an? (?P<s>\w+) (?P<d>positive|negative) correlation \(r=(?P<r>-?[\d.]+), n=(?P<n>\d+)")
_ANOVA = re.compile(r"^(?P<m>.+?) differs significantly across (?P<d>.+?) \((?P<t>[^,]+), p=.*?\): highest in '(?P<top>.+?)' \(mean (?P<tm>[^)]+)\) vs lowest in '(?P<bot>.+?)' \(mean (?P<bm>[^)]+)\)")
_TREND = re.compile(r"^(?P<m>.+?) is trending (?P<d>up|down)")
_ANOM = re.compile(r"^(?P<c>.+?) has (?P<n>[\d,]+) anomalous value")


def _strength(w: str) -> str:
    return {"weak": "a weak", "moderate": "a moderate", "strong": "a strong", "very": "a very strong"}.get(w, f"a {w}")


# ----------------------------------------------------------------------------- the model

PRIORITY = {"High": 0, "Medium": 1, "Low": 2}


def _priority(score: float) -> str:
    return "High" if score >= 70 else "Medium" if score >= 40 else "Low"


def _situation(f: dict, fmt: Fmt, concerns: list[dict]) -> tuple[str, str]:
    """(one-line headline, short plain-language situation)."""
    m = f["metric"]
    parts = [f"{m} totals {fmt.money(f['total'])}" + (f" across {fmt.count(f['rows'])} records" if f.get("rows") else "")]
    if f.get("range"):
        a, b = f["range"]
        parts[0] += f" from {a:%b %Y} to {b:%b %Y}"
    sents = [parts[0] + "."]
    if f.get("profit_total") is not None:
        mg = f.get("margin")
        sents.append(f"Profit is {fmt.money(f['profit_total'])}" + (f", a {fmt.pct(mg)} margin" if mg is not None else "") + ".")
    g, t = f.get("growth"), f.get("trend")
    if g and g.get("pct") is not None:
        mom = f"{g['cur']} {m.lower()} {'rose' if g['pct'] >= 0 else 'fell'} {fmt.pct(abs(g['pct']))} versus {g['prev']}"
        if t and t["direction"] == "up" and g["pct"] < -5:
            sents.append(f"The long-run trend is upward (average {g['grain']}ly {m.lower()} is {fmt.pct(abs(t['pct']))} higher than at the start), but {mom}.")
        elif t and t["direction"] == "down" and g["pct"] > 5:
            sents.append(f"The long-run trend is downward, although {mom}.")
        else:
            sents.append(mom[0].upper() + mom[1:] + ".")
            if t and t["direction"] in ("up", "down") and t["pct"] is not None:
                sents.append(f"Over the whole period the trend is {t['direction']}ward ({fmt.pct(t['pct'], True)} from the early to the recent {g['grain']}s).")
    elif t and t["direction"] != "flat" and t["pct"] is not None:
        sents.append(f"Over the period, {m.lower()} trends {t['direction']}ward ({fmt.pct(t['pct'], True)} early versus recent).")
    head = " ".join(sents[:2])
    return head, " ".join(sents[2:])


def _kpis(f: dict, fmt: Fmt) -> list[dict]:
    k: list[dict] = []
    m = f["metric"]
    if f.get("range"):
        a, b = f["range"]
        span = f"{a:%b %Y} – {b:%b %Y}"
    else:
        span = "all records"
    k.append({"label": f"Total {m.lower()}", "value": fmt.money(f["total"]), "note": span, "tone": "neutral"})
    if f.get("profit_total") is not None:
        mg = f.get("margin")
        k.append({"label": "Total profit", "value": fmt.money(f["profit_total"]), "note": f"{fmt.pct(mg)} margin" if mg is not None else "", "tone": "good" if f["profit_total"] > 0 else "bad"})
    g = f.get("growth")
    if g and g.get("pct") is not None:
        k.append({"label": f"{m} growth", "value": fmt.pct(g["pct"], True), "note": f"{g['cur']} vs {g['prev']}", "tone": "good" if g["pct"] >= 0 else "bad"})
    best = next((d for d in f["dims"] if d["rank"] <= 1 and d["n"] >= 3), None) or (f["dims"][0] if f["dims"] else None)
    if best:
        top = best["rows"].index[0]
        k.append({"label": f"Top {best['label'].lower()}", "value": str(top)[:20], "note": f"{fmt.pct(best['top_share'], dec=0)} of {m.lower()}", "tone": "neutral"})
    lose = next((d for d in sorted(f["dims"], key=lambda d: -d.get("loss_total", 0)) if d.get("loss_total", 0) > 0), None)
    if lose:
        k.append({"label": f"Loss-making {lose['label'].lower()}s", "value": f"{len(lose['losers'])} of {lose['n']}", "note": f"combined loss {fmt.money(lose['loss_total'])}", "tone": "bad"})
    k.append({"label": "Transactions", "value": fmt.count(f["rows"]), "note": f"avg {fmt.money(f['total'] / f['rows'])} each" if f["rows"] else "", "tone": "neutral"})
    return k[:6]


def _signals(f: dict, fmt: Fmt) -> list[dict]:
    """Findings that can be a strength, a risk, or the basis of an action. Each carries its own evidence."""
    s: list[dict] = []
    m = f["metric"]
    g, t = f.get("growth"), f.get("trend")

    if g and g.get("pct") is not None and abs(g["pct"]) >= 10:
        down = g["pct"] < 0
        ya = g.get("year_ago_pct")
        ctx = ""
        if ya is not None:
            same_way = (ya < 0) == down and abs(ya) >= 3   # the same calendar move happened a year ago: part of it is seasonal
            ctx = (f" The same {g['grain']} a year earlier moved {fmt.pct(ya, True)}, so " +
                   ("part of this is a normal seasonal pattern." if same_way else "this is unlikely to be purely seasonal."))
        s.append({"id": "growth", "theme": "decline" if down else "growth", "kind": "concern" if down else "positive", "category": "business", "score": min(90, 45 + abs(g["pct"])) if down else 35,
                  "text": f"{m} {'fell' if down else 'grew'} {fmt.pct(abs(g['pct']))} in {g['cur']} versus {g['prev']}",
                  "evidence": f"{g['cur']}: {fmt.money(g['cur_val'])}; {g['prev']}: {fmt.money(g['prev_val'])}.{ctx}",
                  "why": ("A drop this size in one period can be a one-off, a seasonal dip or the start of a downturn; it is worth knowing which." if down else "Sustained growth is only valuable if it is repeatable."),
                  "investigate": "Yes: find which products, regions or customers drove it." if down else "Monitor: confirm the drivers can be repeated.",
                  "action": f"Find what changed in {g['cur']}: compare each product, region and segment against {g['prev']} and fix the largest gaps first." if down
                  else "Identify what drove the increase and put more capacity behind it.",
                  "impact": f"Closing the gap to {g['prev']} would restore {fmt.money(g['prev_val'] - g['cur_val'])} of {m.lower()} per {g['grain']}." if down else None})
    if t and t["direction"] in ("up", "down") and t["pct"] is not None:
        s.append({"id": "trend", "theme": "trend", "kind": "positive" if t["direction"] == "up" else "concern", "category": "business", "score": 30 if t["direction"] == "up" else 60,
                  "text": f"{m} trends {t['direction']}ward over the period ({fmt.pct(t['pct'], True)}, early versus recent {f['grain']}s)",
                  "evidence": f"Based on {t['n']} complete {f['grain']}s; the pattern is statistically reliable (details in the appendix).", "why": "", "investigate": "", "action": "", "impact": None})

    if f.get("profit_total") is not None:
        mg = f.get("margin")
        if f["profit_total"] < 0 or (mg is not None and mg < 5):
            s.append({"id": "margin", "theme": "margin", "kind": "concern", "category": "financial", "score": 85 if f["profit_total"] < 0 else 60,
                      "text": f"Overall profit margin is only {fmt.pct(mg)}", "evidence": f"Profit {fmt.money(f['profit_total'])} on {fmt.money(f['profit_rev'])} revenue.",
                      "why": "A thin margin leaves little room for cost increases or discounting.", "investigate": "Yes: review pricing and cost by product.",
                      "action": "Review pricing and costs on the lowest-margin products and regions.", "impact": None})
        elif mg is not None and mg >= 15:
            s.append({"id": "margin_ok", "theme": "margin", "kind": "positive", "category": "financial", "score": 25, "text": f"Healthy overall profit margin of {fmt.pct(mg)}",
                      "evidence": f"Profit {fmt.money(f['profit_total'])} on {fmt.money(f['profit_rev'])} revenue.", "why": "", "investigate": "", "action": "", "impact": None})

    # best performers (positive) + losses (financial risk) + concentration (business risk)
    for d in f["dims"][:4]:
        top, tot = d["rows"].index[0], d["rows"]["revenue"].sum()
        if d["rank"] <= 1 and d["n"] >= 3 and not any(x["id"] == "best" for x in s):
            s.append({"id": "best", "theme": "growth", "kind": "positive", "category": "business", "score": 30,
                      "text": f"{top} is the largest {d['label'].lower()}, with {fmt.pct(d['top_share'], dec=0)} of {m.lower()} ({fmt.money(d['rows']['revenue'].iloc[0])})",
                      "evidence": f"Top of {d['n']} {d['label'].lower()} values.", "why": "", "investigate": "", "action": f"Protect and scale what works in {top}.", "impact": None})
        if d["n"] >= 3 and d["top_share"] >= 40 and d["rank"] <= 3 and not any(x["id"] == "conc" for x in s):
            s.append({"id": "conc", "theme": "concentration", "kind": "concern", "category": "business", "score": 35 + min(25, d["top_share"] - 40),
                      "text": f"{fmt.pct(d['top_share'], dec=0)} of {m.lower()} depends on one {d['label'].lower()}: {top}",
                      "evidence": f"{top}: {fmt.money(d['rows']['revenue'].iloc[0])} of {fmt.money(tot)} across {d['n']} {d['label'].lower()} values.",
                      "why": f"If {top} weakens, the total moves with it.", "investigate": "Monitor: no action needed unless the share keeps rising.",
                      "action": f"Set a target to grow the other {d['label'].lower()} values so the business depends less on {top}.", "impact": None})
    lose = next((d for d in sorted(f["dims"], key=lambda d: -d.get("loss_total", 0)) if d.get("loss_total", 0) > 0 and d["n"] >= 3), None)
    if lose:
        L = lose["losers"]
        names = ", ".join(f"{k} ({fmt.money(v)})" for k, v in L["profit"].head(3).items())
        share = lose["loss_total"] / f["profit_total"] * 100 if f.get("profit_total", 0) > 0 else None
        s.append({"id": "losses", "theme": "losses", "kind": "concern", "category": "financial",
                  "score": min(95, 55 + (min(30, share / 2) if share else 20)),
                  "text": f"{len(L)} of {lose['n']} {lose['label'].lower()} values lose money overall",
                  "evidence": f"Combined loss {fmt.money(lose['loss_total'])}" + (f" ({fmt.pct(share, dec=0)} of total profit)" if share else "") + f". Largest: {names}.",
                  "why": "These areas take profit away from the rest of the business; total profit would be higher if they only broke even.",
                  "investigate": f"Yes: check prices, discounts and costs in the {len(L)} loss-making {lose['label'].lower()} values.",
                  "action": f"Review pricing, discounts and costs in the loss-making {lose['label'].lower()} values, starting with {L.index[0]}, or stop selling at a loss.",
                  "impact": f"Up to {fmt.money(lose['loss_total'])} of profit (an upper bound: the loss removed if each area only broke even).",
                  "dim": lose["dim"]})
    dc = f.get("discount")
    if dc and dc["high"][1] < dc["none"][1] and dc["high"][1] < 0:
        s.append({"id": "discount", "theme": "discount", "kind": "concern", "category": "financial", "score": 70 if dc["high_total"] < -0.05 * abs(f.get("profit_total") or 1) else 55,
                  "text": f"Heavily discounted sales lose money on average ({human(dc['col']).lower()} above {dc['cut']:g})",
                  "evidence": f"Average profit per row: {fmt.money(dc['none'][1])} with no discount ({fmt.count(dc['none'][0])} rows), {fmt.money(dc['low'][1])} with a discount up to {dc['cut']:g}, "
                              f"{fmt.money(dc['high'][1])} above {dc['cut']:g} ({fmt.count(dc['high'][0])} rows, {fmt.money(dc['high_total'])} in total).",
                  "why": "Deep discounts can buy volume but here they cost more than they bring in.",
                  "investigate": "Yes: check which products and customers receive the deepest discounts.",
                  "action": f"Set an approval rule or a ceiling for {human(dc['col']).lower()} above {dc['cut']:g}, and review the products where it is used most.",
                  "impact": f"The {fmt.count(dc['high'][0])} heavily discounted rows lost {fmt.money(-dc['high_total'])} in total.", "dim": None})
    for u in f.get("unusual", []):
        if u["side"] == "high":
            heavy = (u["share"] or 0) >= 15
            s.append({"id": "big_" + u["label"], "theme": "unusual", "kind": "concern", "category": "unusual", "score": 50 if heavy else 25,
                      "text": f"{fmt.count(u['count'])} unusually large {u['label'].lower()} transactions ({fmt.pct(u['pct_rows'])} of rows)",
                      "evidence": f"Together {fmt.money(u['sum'])}" + (f", {fmt.pct(u['share'], dec=0)} of total {u['label'].lower()}" if u["share"] is not None else "") + f"; the largest is {fmt.money(u['extreme'])}.",
                      "why": "A few very large orders can make averages and trends look better or worse than normal business.",
                      "investigate": "Yes: confirm the largest orders are real." if heavy else "Monitor: they look like genuine large orders; keep them in the figures.",
                      "action": "Confirm the largest orders with the sales team; keep them in the figures unless they turn out to be entry errors.", "impact": None})
        else:
            s.append({"id": "loss_" + u["label"], "theme": "unusual", "kind": "concern", "category": "unusual", "score": 55,
                      "text": f"{fmt.count(u['count'])} transactions lost an unusually large amount ({u['label'].lower()} at or below {fmt.money(u['extreme'])})",
                      "evidence": f"Together {fmt.money(u['sum'])}; the worst single transaction is {fmt.money(u['extreme'])}.",
                      "why": "A handful of very large losses can erase the profit from many normal sales.",
                      "investigate": "Yes: review the worst transactions (price, discount, cost).", "action": "Review the worst transactions one by one to see whether price, discount or cost caused the loss.", "impact": None})
    return s


_QUALITY_WHY = {
    "missing": ("Totals and averages ignore blank cells, so figures may be understated.", "Yes: find out why values are blank."),
    "duplicate": ("Duplicate rows count the same sale twice and inflate totals.", "Yes: confirm they are true duplicates before removing."),
    "constant": ("A column with one value carries no information.", "No: safe to ignore."),
    "whitespace": ("Stray spaces can split one name into two groups in reports.", "Low: tidy the spelling when convenient."),
    "mixed": ("Mixed data types can break sums and sorting.", "Yes: standardise the column."),
}


def _quality_items(report: dict, df: pd.DataFrame | None) -> list[dict]:
    items = []
    for i in (report.get("quality") or {}).get("issues", []) or []:
        t = str(i.get("type", ""))
        if t == "outliers":
            continue  # extreme values are reported as unusual transactions, not as data errors
        key = "missing" if "missing" in t or "null" in t else "duplicate" if "duplicate" in t else "constant" if "constant" in t else "whitespace" if "whitespace" in t else "mixed" if "mixed" in t or "type" in t else None
        why, inv = _QUALITY_WHY.get(key, ("This can reduce the reliability of the figures.", "Review when convenient."))
        msg = str(i.get("message", t)).rstrip(".")
        if i.get("column"):
            msg = msg.replace("Column", f"“{i['column']}”", 1) if msg.startswith("Column") else f"{msg} in “{i['column']}”"
        items.append({"text": msg, "why": why, "investigate": inv, "severity": i.get("severity", "low")})
    return items


def _drivers(report: dict, f: dict, df: pd.DataFrame | None, fmt: Fmt) -> tuple[list[dict], list[dict]]:
    """(business-language relationships, items kept out of the business sections with the reason)."""
    out, excluded = [], []
    cols = set(df.columns) if df is not None else set()

    def code(n: str) -> bool:
        return is_code_column(n, df[n] if n in cols else None)

    for i in report.get("insights", []):
        text = str(i.get("text", ""))
        kind = i.get("kind")
        if kind == "correlation" and (m := _CORR.match(text)):
            a, b = m["a"], m["b"]
            if code(a) or code(b):
                excluded.append({"text": text, "reason": f"“{a if code(a) else b}” is an identifier or code, not a business measure."})
                continue
            dcx = f.get("discount")
            if dcx and dcx["col"] in (a, b) and any(_PROFIT.search(x) for x in (a, b)):
                continue  # already explained, with numbers, by the discount item below
            up = m["d"] == "positive"
            out.append({"headline": f"{human(a)} and {human(b).lower()} move {'together' if up else 'in opposite directions'}",
                        "body": f"Rows with higher {human(a).lower()} tend to have {'higher' if up else 'lower'} {human(b).lower()} ({m['s']} relationship).",
                        "caveat": "This is a pattern in the data, not proof that one causes the other; product mix, region or customer type may also play a part.", "kind": "relationship"})
        elif kind == "comparison" and (m := _ANOVA.match(text)):
            if code(m["m"]) or code(m["d"]):
                excluded.append({"text": text, "reason": f"“{m['m'] if code(m['m']) else m['d']}” is an identifier or code, not a business measure."})
                continue
            out.append({"headline": f"Average {human(m['m']).lower()} differs by {human(m['d']).lower()}",
                        "body": f"It is highest in {m['top']} (average {m['tm']}) and lowest in {m['bot']} (average {m['bm']}); the difference is larger than chance would explain.",
                        "caveat": "The test shows the groups differ, not why they differ.", "kind": "comparison"})
        elif kind == "trend" and (m := _TREND.match(text)):
            if code(m["m"]):
                excluded.append({"text": text, "reason": f"“{m['m']}” is an identifier or code; a trend in it has no business meaning."})
        elif kind == "anomaly" and (m := _ANOM.match(text)) and code(m["c"]):
            excluded.append({"text": text, "reason": f"“{m['c']}” is an identifier or code."})
    dc = f.get("discount")
    if dc:
        rel = ("lower" if dc["high"][1] < dc["none"][1] else "higher")
        out.insert(0, {"headline": f"Deeper {human(dc['col']).lower()}s go with {rel} profit",
                       "body": f"Average profit per row is {fmt.money(dc['none'][1])} with no discount, {fmt.money(dc['low'][1])} with a discount up to {dc['cut']:g} and {fmt.money(dc['high'][1])} above {dc['cut']:g}.",
                       "caveat": "Discounted rows may also differ in product or customer; this shows the pattern, not proof that discounts alone cause the lower profit.", "kind": "relationship"})
    for st in [s for sec in (report.get("autopilot") or {}).get("sections", []) if sec.get("id") == "root_cause" for s in sec.get("statements", [])]:
        if st.get("kind") in ("why", "context"):
            t = st["text"]
            head = ("Is it seasonal?" if st["kind"] == "context" else "Price versus volume" if re.search(r"volume effect|price and mix", t) else
                    "Where it is concentrated" if re.search(r"pocket|strongest", t) else "What drove the latest change")
            out.append({"headline": head, "body": t, "caveat": "", "kind": "driver"})
    g = f.get("growth")
    if g and g.get("pct") is not None and f.get("trend") and f["trend"]["direction"] == "up" and g["pct"] < -5:
        out.insert(0, {"headline": "A recent dip inside a rising trend",
                       "body": f"{f['metric']} fell in {g['cur']}, yet the long-run trend is upward ({fmt.pct(f['trend']['pct'], True)} early vs recent). One weak {g['grain']} does not by itself reverse that trend, but it deserves a look.",
                       "caveat": "", "kind": "context"})
    seen, uniq = set(), []
    for x in out:
        if x["body"] not in seen:
            seen.add(x["body"])
            uniq.append(x)
    return uniq[:7], excluded


def _risk_groups(f: dict, signals: list[dict], quality: list[dict], report: dict, df: pd.DataFrame | None, fmt: Fmt) -> list[dict]:
    def row(x):
        return {"text": x["text"], "evidence": x.get("evidence", ""), "why": x.get("why", ""), "investigate": x.get("investigate", "")}

    groups = [
        {"key": "business", "title": "Business risks", "items": [row(x) for x in signals if x["kind"] == "concern" and x["category"] == "business"]},
        {"key": "financial", "title": "Financial risks", "items": [row(x) for x in signals if x["kind"] == "concern" and x["category"] == "financial"]},
        {"key": "unusual", "title": "Unusual transactions", "items": [row(x) for x in signals if x["category"] == "unusual"]},
        {"key": "quality", "title": "Data-quality problems", "items": [{"text": q["text"], "evidence": "", "why": q["why"], "investigate": q["investigate"]} for q in quality]},
    ]
    stat = []
    for i in report.get("insights", []):
        if i.get("kind") == "anomaly" and (m := _ANOM.match(str(i.get("text", "")))) and not is_code_column(m["c"], df[m["c"]] if df is not None and m["c"] in df.columns else None):
            pct = re.search(r"\(([\d.]+)% of rows\)", i["text"])
            stat.append({"text": f"{human(m['c'])}: {m['n']} values" + (f" ({pct[1]}% of rows)" if pct else "") + " sit far from the typical value",
                         "evidence": "Found with a median-based test; record-level detail is in the appendix.",
                         "why": "In sales and profit data this is usually normal skew from a few very large or very small transactions, not an error.",
                         "investigate": "No, unless the largest rows look wrong; do not remove them just because they are extreme."})
    groups.append({"key": "statistical", "title": "Statistical anomalies", "items": stat})
    return groups


_THEME_ORDER = ["losses", "discount", "decline", "margin", "concentration", "unusual", "quality", "growth"]


def _recommendations(signals: list[dict], quality: list[dict], report: dict) -> list[dict]:
    """At most five actions, one per theme, each backed by the evidence that triggered it."""
    cand: list[dict] = []
    for s in signals:
        if s["kind"] == "concern" and s.get("action") and s["theme"] not in ("trend",):
            cand.append({"theme": s["theme"], "problem": s["text"], "evidence": s["evidence"], "why": s["why"], "action": s["action"], "impact": s.get("impact"), "score": s["score"]})
    ql = [q for q in quality if q["severity"] in ("high", "medium") or "duplicate" in q["text"].lower() or "missing" in q["text"].lower()]
    if ql:
        top = ql[0]
        cand.append({"theme": "quality", "problem": f"Data-quality issue: {top['text']}", "evidence": "; ".join(q["text"] for q in ql[:3]) + ".", "why": top["why"],
                     "action": "Review the affected records with the data owner and correct them at the source before the next report.", "impact": None, "score": 45})
    pos = [s for s in signals if s["id"] == "best"]
    if pos and not any(c["theme"] in ("losses", "decline") for c in cand[:2]):
        cand.append({"theme": "growth", "problem": "Build on the strongest performer", "evidence": pos[0]["text"] + ".", "why": "Growth is cheapest where demand already exists.", "action": pos[0]["action"], "impact": None, "score": 30})
    best: dict[str, dict] = {}
    for c in cand:
        if c["theme"] not in best or c["score"] > best[c["theme"]]["score"]:
            best[c["theme"]] = c
    out = sorted(best.values(), key=lambda c: -c["score"])[:5]
    for c in out:
        c["priority"] = _priority(c["score"])
    return out


def _chart_blocks(f: dict, fmt: Fmt) -> list[dict]:
    """Charts for the performance section, each with what-it-shows / why-it-matters text computed from the plotted data."""
    blocks: list[dict] = []
    m = f["metric"]
    ser = f.get("series") or []
    if len(ser) >= 3:
        tail = ser[-24:]
        has_p = f.get("has_profit") and all(x["profit"] is not None for x in tail)
        spec = {"type": "line", "title": f"{m} per {f['grain']}", "x": "t", "y": [m] + (["Profit"] if has_p else []),
                "data": [{"t": x["p"], m: x["revenue"], **({"Profit": x["profit"]} if has_p else {})} for x in tail]}
        vals = [x["revenue"] for x in tail]
        pk = int(np.argmax(vals))
        last = tail[-1]
        what = f"{m} for each of the last {len(tail)} {f['grain']}s. Green marks the highest {f['grain']} ({tail[pk]['p']}, {fmt.money(vals[pk])}); orange marks the latest ({last['p']}, {fmt.money(last['revenue'])})."
        if not last["complete"]:
            what += f" {last['p']} is incomplete, so it is not a fair comparison."
        gap = (vals[-1] - vals[pk]) / vals[pk] * 100 if vals[pk] else 0
        why = (f"The latest {f['grain']} is {fmt.pct(abs(gap), dec=0)} below the peak, so recent momentum has weakened." if gap < -15 else
               f"The latest {f['grain']} is at or near the peak, so momentum is strong." if gap > -5 else f"The latest {f['grain']} is somewhat below the peak.")
        if has_p:
            neg = [x for x in tail if x["profit"] < 0]
            why += f" Profit was negative in {len(neg)} of these {f['grain']}s." if neg else ""
        blocks.append({"spec": spec, "what": what, "why": why})
    # best vs worst: profit when available (red = loss), else revenue
    cands = [d for d in f["dims"] if 4 <= d["n"] <= 60]
    lead = max((d for d in cands if d.get("loss_total", 0) > 0), key=lambda d: d["loss_total"], default=None) or next(iter(cands), None)
    if lead is not None:
        g = lead["rows"]
        if f.get("has_profit") and "profit" in g:
            sel = pd.concat([g.nlargest(5, "profit"), g.nsmallest(5, "profit")]).drop_duplicates().sort_values("profit", ascending=False)
            spec = {"type": "hbar", "title": f"Profit by {lead['label'].lower()}: best and worst", "x": lead["dim"], "y": ["Profit"],
                    "data": [{lead["dim"]: str(k), "Profit": float(v)} for k, v in sel["profit"].items()]}
            neg = sel[sel["profit"] < 0]
            what = f"The {min(5, len(sel))} most and least profitable {lead['label'].lower()} values. Blue bars earn money; red bars lose money."
            why = (f"{len(neg)} of the {len(sel)} shown lose money (combined {fmt.money(-neg['profit'].sum())}), which holds back total profit." if len(neg)
                   else f"All shown earn a profit, but the gap between {sel.index[0]} ({fmt.money(sel['profit'].iloc[0])}) and {sel.index[-1]} ({fmt.money(sel['profit'].iloc[-1])}) shows where effort pays off most.")
        else:
            sel = g.nlargest(8, "revenue")
            spec = {"type": "hbar", "title": f"{m} by {lead['label'].lower()}", "x": lead["dim"], "y": [m],
                    "data": [{lead["dim"]: str(k), m: float(v)} for k, v in sel["revenue"].items()]}
            what = f"The {len(sel)} largest {lead['label'].lower()} values by {m.lower()}."
            why = f"{sel.index[0]} leads with {fmt.pct(lead['top_share'], dec=0)} of the total; the top {min(3, len(sel))} together hold {fmt.pct(g['revenue'].head(3).sum() / g['revenue'].sum() * 100, dec=0)}."
        blocks.append({"spec": spec, "what": what, "why": why})
    return blocks


def _performance_tables(f: dict, fmt: Fmt) -> list[dict]:
    tabs = []
    for d in f["dims"][:3]:
        g = d["rows"]
        tot = g["revenue"].sum()
        has_p = "profit" in g
        k = min(3, len(g) // 2) if len(g) >= 2 else 1
        rows = []
        for tag, part in (("Best", g.head(k)), ("Worst", g.tail(k)[::-1])):
            for name, r in part.iterrows():
                rows.append([tag, str(name)[:28], fmt.money(r["revenue"]), fmt.pct(r["revenue"] / tot * 100, dec=1)] + ([fmt.money(r["profit"])] if has_p else []))
        tabs.append({"title": f"{d['label']}: best and worst by {f['metric'].lower()}", "header": ["", d["label"], f["metric"], "Share"] + (["Profit"] if has_p else []), "rows": rows,
                     "note": f"{d['n']} {d['label'].lower()} values in total." + ("" if not has_p else " Profit can be negative even where sales are high.")})
    return tabs


def _methodology(f: dict, fmt: Fmt, report: dict) -> list[str]:
    m = []
    m.append(f"Figures are calculated from the {fmt.count(f.get('rows', 0))} records of the source dataset. Amounts are in the dataset's own units; no currency conversion is applied.")
    if f.get("revenue_col"):
        m.append(f"Sales / revenue is the “{f['revenue_col']}” column" + (f"; profit is the “{f['profit_label']}” column." if f.get("has_profit") and f.get("profit_label") != "profit" else
                                                                         "; profit is revenue minus cost on rows with both." if f.get("has_profit") else "; no profit or cost column was found."))
    if f.get("grain"):
        m.append(f"Time is grouped by {f['grain']}. Growth compares the latest complete {f['grain']} with the one before it. A period counts as complete when at least 80% of its days have data. "
                 "The long-run trend compares the average of the last third of complete periods with the first third, and calls it a trend only when a Spearman rank test on all complete periods is reliable (p < 0.05, |rho| > 0.3).")
    m.append("Best / worst tables rank groups by total sales. Loss-making groups are those whose total profit is below zero.")
    m.append("Unusual transactions use the 3 × interquartile-range rule. Statistical anomalies use median / MAD robust z-scores (threshold 3.5; a standard z-score above 3 when more than half the values are identical). Neither is a reason to delete rows.")
    m.append("Correlations are Spearman rank correlations; group differences use ANOVA or Kruskal-Wallis; trends use the Kendall tau test with a Theil-Sen slope.")
    m.append("Identifier and code columns (for example postal codes, ids, row numbers) are excluded from business trends and relationships.")
    m.append("“Verified” means the calculation was independently recomputed from the raw data. It confirms the arithmetic, not that the business conclusion is correct.")
    return m


def _appendix(report: dict, f: dict, df: pd.DataFrame | None, excluded: list[dict], fmt: Fmt) -> dict:
    stats = []
    for i in report.get("insights", []):
        if i.get("kind") in ("trend", "correlation", "comparison", "anomaly", "concentration"):
            stats.append({"kind": {"trend": "Trend", "correlation": "Correlation", "comparison": "Group difference", "anomaly": "Anomaly", "concentration": "Concentration"}[i["kind"]],
                          "text": i["text"], "verified": bool(i.get("verified"))})
    anomalies = []
    if df is not None:
        cols = []
        for i in report.get("insights", []):
            m = _ANOM.match(str(i.get("text", ""))) if i.get("kind") == "anomaly" else None
            if m and m["c"] not in cols and not is_code_column(m["c"], df[m["c"]] if m["c"] in df.columns else None):
                cols.append(m["c"])
        anomalies = robust_anomalies(infer_types(df), cols)
    checks = (report.get("validation") or {}).get("checks", [])
    ex = report.get("executive") or {}
    ver = ex.get("verification") or {}
    return {"stats": stats, "anomalies": anomalies, "excluded": excluded, "checks": [{"claim": c.get("claim", ""), "passed": bool(c.get("passed")), "detail": c.get("detail", "")} for c in checks],
            "fact_checks": {"passed": sum(bool(v.get("verified")) for v in ver.values()), "total": len(ver)} if ver else None,
            "quality_issues": (report.get("quality") or {}).get("issues", []) or [], "quality_score": (report.get("quality") or {}).get("score"),
            "methodology": _methodology(f, fmt, report), "sql": report.get("sql"), "dataset": {"rows": f.get("rows"), "cols": f.get("cols")}}


def build_business_report(report: dict, df: pd.DataFrame | None = None, dataset_name: str | None = None, mode: str | None = None) -> dict:
    """The model the PDF renders. `report` is the analysis / executive report dict; `df` the primary table when available."""
    fmt = Fmt(mode or report.get("mode") or (report.get("executive") or {}).get("mode") or "standard")
    sources = report.get("datasets") or ([dataset_name] if dataset_name else [])
    model: dict = {"title": report.get("title", "Business report"), "sources": sources, "fmt": fmt, "notes": [], "mode": "focused"}
    full = df is not None and (report.get("autopilot") or report.get("executive") or report.get("kind") == "executive")
    facts = compute_facts(df, fmt) if df is not None and full else None
    if not full or facts is None or facts.get("revenue_col") is None:
        model["facts"] = facts
        model["notes"] += (facts or {}).get("notes", [])
        if df is not None and full:
            model["notes"].append("A full business review needs a numeric sales or amount column; this report shows the available results only.")
        return model
    model["mode"], model["facts"] = "full", facts
    model["notes"] += facts["notes"]
    signals = _signals(facts, fmt)
    quality = _quality_items(report, df)
    drivers, excluded = _drivers(report, facts, df, fmt)
    concerns = sorted([s for s in signals if s["kind"] == "concern"], key=lambda s: -s["score"])
    positives = sorted([s for s in signals if s["kind"] == "positive"], key=lambda s: -s["score"])
    headline, situation = _situation(facts, fmt, concerns)
    model["overview"] = {"headline": headline, "situation": situation, "kpis": _kpis(facts, fmt), "positives": positives[:3], "concerns": concerns[:3]}
    model["performance"] = {"blocks": _chart_blocks(facts, fmt), "tables": _performance_tables(facts, fmt)}
    model["drivers"] = drivers
    model["risks"] = _risk_groups(facts, signals, quality, report, df, fmt)
    model["recommendations"] = _recommendations(signals, quality, report)
    model["appendix"] = _appendix(report, facts, df, excluded, fmt)
    model["quality_score"] = (report.get("quality") or {}).get("score")
    return model
