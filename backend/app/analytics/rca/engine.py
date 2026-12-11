"""Autonomous root cause analysis: detect KPI changes, test explanations, verify every number, score confidence, recommend.

    run_rca(df, table)  ->  { scan, investigations[ findings, ruled_out, recommendations, charts, ... ], verification, budget, explain }

What it claims, and what it never claims
* It finds where a change sits (exact arithmetic), what is unusual (statistics) and what moves together with it (association).
* It never says a factor *caused* the change. Wording is generated per evidence level and checked by `language.check`.
* It is bounded: time, KPIs, hypotheses, SQL checks, dimensions and group sizes are all capped by `Budget`; anything skipped is reported."""
from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from backend.app.analytics.facts import FactBook, verify_facts
from backend.app.analytics.rca import confidence as C
from backend.app.analytics.rca import hypotheses as H
from backend.app.analytics.rca import language as L
from backend.app.analytics.rca.budget import Budget
from backend.app.analytics.rca.detect import RECORDS, Kpi, detect_changes, humanize
from backend.app.analytics.rca.hypotheses import Inv, _fmt_amount
from backend.app.analytics.root_cause import GRAIN_FREQ, run_root_cause
from backend.app.analytics.story import stmt
from backend.app.analytics.utils import is_code_column, jsonable
from backend.app.core.exceptions import AppError

VERDICT_RANK = {"supported": 0, "inconclusive": 1, "not_supported": 2}
METHOD = ("Scan: every KPI is compared across consecutive complete periods and judged against its own history (robust z-score, Benjamini-Hochberg across KPIs, "
          "seasonal expectation, changepoint search). Investigate: notable changes are decomposed exactly by segment, then tested for one-off rows, missing days, "
          "volume vs price, seasonality, trend breaks and associated measures. Verify: every number is recomputed with SQL or an independent method. "
          "Score: confidence combines effect size, statistical evidence, robustness, data volume and verification, and is capped by the kind of evidence.")


# ------------------------------------------------------------------------------------------------ helpers
def _kpi_facts(inv: Inv) -> dict:
    """Facts about the KPI itself, so statements and shares cite verified numbers."""
    fb, k = inv.fb, inv.kpi
    if k.kind == "additive":
        unit = "count" if k.unit == "count" else "currency"
        p1 = fb.base(f"{k.label} in {inv.cur}", inv.kval(inv.f(inv.cur)), inv.sql_total(inv.cur, k.num), unit)
        p0 = fb.base(f"{k.label} in {inv.prev}", inv.kval(inv.f(inv.prev)), inv.sql_total(inv.prev, k.num), unit)
        delta = fb.derived(f"Change in {k.label}", "diff", [p1, p0], unit)
        pct = fb.derived(f"% change in {k.label}", "pct_change", [p1, p0], "pct")
        return {"p1": p1, "p0": p0, "delta": delta, "pct": pct, "unit": unit}
    ids = {}
    for tag, p in (("0", inv.prev), ("1", inv.cur)):
        ids["N" + tag] = fb.base(f"{humanize(k.num)} in {p}", float(inv.f(p)[k.num].sum()), inv.sql_total(p, k.num), "currency")
        ids["D" + tag] = fb.base(f"{humanize(k.den)} in {p}", float(inv.f(p)[k.den].sum()), inv.sql_total(p, k.den), "currency")
    unit = "pct" if inv.scale == 100.0 else "currency"
    r0 = fb.derived(f"{k.label}, {inv.prev}", "ratio", [ids["N0"], ids["D0"]], unit)
    r1 = fb.derived(f"{k.label}, {inv.cur}", "ratio", [ids["N1"], ids["D1"]], unit)
    if inv.scale == 100.0:
        r0 = fb.derived(f"{k.label} in {inv.prev}", "scale", [r0], "pct", extra=[100.0])
        r1 = fb.derived(f"{k.label} in {inv.cur}", "scale", [r1], "pct", extra=[100.0])
    delta = fb.derived(f"Change in {k.label}", "diff", [r1, r0], "number" if inv.scale == 100.0 else unit)
    pct = fb.derived(f"% change in {k.label}", "pct_change", [r1, r0], "pct")
    return {"p1": r1, "p0": r0, "delta": delta, "pct": pct, "unit": unit}


def _closure(by: dict, ids: list[str]) -> set[str]:
    need: set[str] = set()

    def mark(i):
        if i in need or i not in by:
            return
        need.add(i)
        for j in by[i]["inputs"]:
            mark(j)
    for i in ids:
        mark(i)
    return need


def _verify(facts: list[dict], tables: dict, hyps: list[dict], budget: Budget) -> dict:
    """Re-execute the numbers behind the hypotheses with SQL, within the SQL budget. Hypotheses are checked in priority order; those
    that do not fit are reported as unverified (and dropped), never silently trusted."""
    by = {f["id"]: f for f in facts}
    ver: dict[str, dict] = {}
    todo = [h for h in hyps if h["facts"]]
    all_ids = [i for h in todo for i in h["facts"]]
    need = _closure(by, all_ids)
    n_sql = sum(1 for i in need if by[i]["sql"])
    if budget.time_ok("verification") and budget.spend("sql_checks", n_sql):
        sub = [{**by[i], "key": True} for i in by if i in need]
        return verify_facts(sub, tables, only_key=True)
    for h in todo:   # over budget: verify as many hypotheses as fit, best first
        ids = _closure(by, h["facts"])
        n = sum(1 for i in ids if by[i]["sql"] and i not in ver)
        if budget.time_ok("verification") and budget.spend("sql_checks", n):
            ver.update(verify_facts([{**by[i], "key": True} for i in by if i in ids], tables, only_key=True))
        else:
            for i in h["facts"]:
                ver.setdefault(i, {"verified": False, "detail": "not verified: SQL check budget or time limit reached"})
    return ver


def _frac_verified(h: dict, ver: dict) -> float:
    if not h["facts"]:
        return 1.0 if any(r["check"].startswith("Independent") for r in h["robustness"]) else 0.6
    return sum(bool(ver.get(f, {}).get("verified")) for f in h["facts"]) / len(h["facts"])


def _waterfall(inv: Inv, rows: list[dict], total: float, dim: str, change: dict) -> dict:
    top = sorted(rows, key=lambda r: -abs(r["effect"]))[:6]
    other = total - sum(r["effect"] for r in top)
    start, end = inv.kval(inv.f(inv.prev)), inv.kval(inv.f(inv.cur))
    data = [{"label": f"{inv.prev}", "value": start, "kind": "start"}]
    data += [{"label": r["group"], "value": r["effect"], "kind": "delta", "share_pct": r["share_pct"]} for r in top]
    if abs(other) > 1e-9 * max(1.0, abs(total)):
        data.append({"label": "All other", "value": other, "kind": "delta", "share_pct": H._share(other, total)})
    data.append({"label": f"{inv.cur}", "value": end, "kind": "end"})
    return {"type": "waterfall", "title": f"What moved {inv.kpi.label.lower()} from {inv.prev} to {inv.cur}, by {humanize(dim)}", "dimension": dim, "unit": inv.unit, "data": data,
            "note": "Exact split: bars add up to the total change. It shows where the change sits, not why it happened."}


def _timeline(inv: Inv, change: dict, hyps: list[dict]) -> dict:
    sc = inv.scale
    pts = [{"t": s["t"], "value": s["v"] * sc, "complete": s["complete"]} for s in change["series"]]
    marks = [{"t": str(inv.prev), "kind": "previous", "label": "Previous period"}, {"t": str(inv.cur), "kind": "current", "label": "Current period"}]
    cp = change.get("changepoint")
    if cp and cp.get("p_perm", 1) <= 0.05 and cp.get("shift_pct") is not None and abs(cp["shift_pct"]) >= 10:
        marks.append({"t": cp["period"], "kind": "changepoint", "label": f"Level shift starts ({cp['shift_pct']:+.0f}%)" + (" - may be a gradual trend" if cp["trend_like"] else "")})
    band = next((h["band"] for h in hyps if h["kind"] == "trend" and h.get("band")), None)
    if band:
        band = {**band, "lo": band["lo"] * sc, "hi": band["hi"] * sc, "predicted": band["predicted"] * sc}
    return {"type": "timeline", "title": f"{inv.kpi.label} by {inv.grain}", "unit": inv.unit, "data": pts, "marks": marks, "band": band,
            "note": "Unfinished periods are shown faded and never compared."}


# ------------------------------------------------------------------------------------------------ one investigation
def _investigate(change: dict, i: int, dd: pd.DataFrame, roles: dict, scan: dict, table: str, mode: str, budget: Budget, forced: bool) -> dict:
    k: Kpi = scan["_kpis"][change["kpi"]]
    grain = change["grain"]
    freq = GRAIN_FREQ[grain]
    cur, prev = pd.Period(change["current"], freq=freq), pd.Period(change["previous"], freq=freq)
    skip = {k.num, k.den, RECORDS, roles["date"]}
    dims = [c for c in roles["dimensions"] if c in dd.columns and c not in skip and not is_code_column(c, dd[c])]
    dims = dims[: budget.max_dimensions + 2]
    fb = FactBook(table, mode, f"K{i}H")
    inv = Inv(d=dd, roles=roles, date=roles["date"], grain=grain, kpi=k, cur=cur, prev=prev, table=table, fb=fb, budget=budget, per=scan["_per"], info=scan["_info"], dims=dims, mode=mode)
    inv.kf = _kpi_facts(inv)
    total = fb.value(inv.kf["delta"])
    steps = [f"Compared {cur} with {prev}: {k.label} {change['change_pct']:+.1f}%" if change["change_pct"] is not None else f"Compared {cur} with {prev}"]

    rc = None
    if k.kind == "additive":
        try:
            rc = run_root_cause(dd, table, metric=k.num, date_col=roles["date"], grain=grain, current=str(cur), previous=str(prev), dimensions=dims or None, mode=mode, prefix=f"K{i}R")
        except AppError as e:
            inv.notes.append(f"Volume/price split unavailable: {e}")

    hyps: list[dict] = []
    segs, recon, tables = H.h_segments(inv, total)
    H.adjust_segment_q(segs)
    hyps += segs
    steps.append(f"Split the change exactly by {len(tables)} dimension(s): {', '.join(humanize(x) for x in tables)}")
    hyps += H.h_breadth(inv, segs, total)
    hyps += H.h_outliers(inv, total)
    hyps += H.h_coverage(inv, total)
    hyps += H.h_volume_price(inv, rc, total)
    if rc and rc.get("cells") and rc["cells"][0]["share_of_change_pct"] is not None and abs(rc["cells"][0]["share_of_change_pct"]) >= H.MATERIAL and budget.spend("hypotheses"):
        c0 = rc["cells"][0]
        hyps.append(H._hyp(inv, "X-1", "segment_pair", "accounting", f"{humanize(c0['dim1']).capitalize()} “{c0['value1']}” × {humanize(c0['dim2'])} “{c0['value2']}”", verdict="supported", effect=c0["change"],
                           share_pct=c0["share_of_change_pct"], facts=list(c0["facts"]), data={"rows_current": len(inv.f(cur)), "rows_previous": len(inv.f(prev))},
                           summary=L.phrase("accounting", f"The combination of {humanize(c0['dim1'])} “{c0['value1']}” and {humanize(c0['dim2'])} “{c0['value2']}”", amount=_fmt_amount(inv, c0["change"]), share=f"{abs(c0['share_of_change_pct']):.0f}%"),
                           robustness=[{"check": "Effects reconcile to the total", "passed": all(r["passed"] for r in rc["reconciliation"]), "detail": "exact"}],
                           caveats=["A combination can look large simply because it is a large combination; compare with the single-dimension results."], confirm=["Look at that exact combination first."]))
    hyps += H.h_seasonal(inv, change)
    hyps += H.h_trend(inv, change)
    hyps += H.h_baseline(inv, change)
    hyps += H.h_associations(inv, change)
    steps.append(f"Tested {len(hyps)} explanation(s): segments, concentration, one-off rows, missing days, volume vs price, seasonality, trend break, associations")

    # ---- verification: SQL / independent recomputation of every number a finding cites
    facts_all = fb.facts + (rc["facts"] if rc else [])
    tabs = {table: dd.drop(columns=[c for c in dd.columns if str(c).startswith("__")], errors="ignore")}
    ranked_for_verify = sorted(hyps, key=lambda h: (VERDICT_RANK[h["verdict"]], -abs(h.get("share_pct") or 0)))
    ver = _verify(facts_all, tabs, ranked_for_verify, budget)
    if rc:
        ver = {**rc["verification"], **ver}
    kept, dropped = [], []
    for h in hyps:
        frac = _frac_verified(h, ver)
        if h["facts"] and frac < 1.0:
            dropped.append({"id": h["id"], "title": h["title"], "reason": "A number behind this finding failed independent verification, so it is not shown as a finding."})
            continue
        h["confidence"] = C.score(h, frac)
        if h["kind"] == "breadth":   # a description of segment results can never be more certain than the segment it describes
            top = next((s for s in kept if s["kind"] == "segment" and s["dimension"] == h["dimension"] and s["id"].endswith("-1")), None)
            if top is not None and top["confidence"]["score"] < h["confidence"]["score"]:
                h["confidence"] = {**h["confidence"], "score": top["confidence"]["score"], "label": top["confidence"]["label"], "capped_by": f"it describes {top['id']}, which scores lower"}
        h["verified"] = True
        h["verification"] = [{"fact": f, **ver.get(f, {})} for f in h["facts"]]
        kept.append(h)
    ok_facts = sum(1 for v in ver.values() if v.get("verified"))
    steps.append(f"Re-checked {len(ver)} numbers with SQL / formulas: {ok_facts} confirmed" + (f", {len(dropped)} finding(s) withheld" if dropped else ""))

    # A few rows, or an unusual previous period, can make everything else look like a finding. Say so, and rank those first.
    explain_away = [h for h in kept if h["kind"] in ("outlier", "baseline") and h["verdict"] == "supported" and h["confidence"]["score"] >= 0.6]
    for h in kept:
        if explain_away and h["kind"] in ("segment", "segment_pair", "volume_price", "breadth") and h["verdict"] != "not_supported":
            src = explain_away[0]
            C.apply_cap(h, 0.50, f"much of the change may come from {'a few individual rows' if src['kind'] == 'outlier' else 'an unusual previous period'} (see {src['id']})")
            h["caveats"] = [*h["caveats"], f"See {src['id']}: " + ("a handful of rows account for much of the change." if src["kind"] == "outlier" else "the previous period was itself unusual.")]
    first = {h["id"] for h in explain_away}
    findings = sorted([h for h in kept if h["verdict"] != "not_supported"], key=lambda h: (VERDICT_RANK[h["verdict"]], h["id"] not in first, not h.get("sharp"), -h["confidence"]["score"], -abs(h.get("share_pct") or 0)))
    ruled_out = [h for h in kept if h["verdict"] == "not_supported"]
    recs = _recommendations(inv, [h for h in findings if h["verdict"] == "supported" or h.get("sharp")])
    charts = {"waterfalls": {d: _waterfall(inv, rows, total, d, change) for d, rows in tables.items() if rows}, "timeline": _timeline(inv, change, kept)}
    ver_all = {**ver}
    statements = _statements(inv, change, findings, ver_all)
    return {"kpi": k.key, "label": k.label, "forced": forced, "change": change, "total_change": total, "unit": inv.unit, "findings": findings[:10], "ruled_out": ruled_out, "dropped": dropped,
            "recommendations": recs, "charts": charts, "breakdown": tables, "reconciliation": recon + (rc["reconciliation"] if rc else []), "notes": inv.notes, "steps": steps,
            "summary": _summary(inv, change, findings, ruled_out), "statements": statements, "facts": facts_all, "verification": ver_all, "dimensions_examined": list(tables),
            "base_facts": inv.kf}


def _summary(inv: Inv, change: dict, findings: list[dict], ruled_out: list[dict]) -> str:
    d = "fell" if change["change"] < 0 else "rose"
    pct = f"{abs(change['change_pct']):.1f}%" if change["change_pct"] is not None else _fmt_amount(inv, change["change"]).lstrip("+-")
    if change["measure"] == "pp":
        pct = f"{abs(change['measure_value']):.1f} percentage points"
    s = f"{change['label']} {d} {pct} between {change['previous']} and {change['current']}."
    sup = [h for h in findings if h["verdict"] == "supported"]
    if sup:
        s += f" Strongest evidence: {sup[0]['summary']}"
        s += f" {len(sup)} factor(s) are supported by the data and {len(ruled_out)} were checked and not supported."
    else:
        s += f" No single factor stands out; {len(ruled_out)} possible explanation(s) were checked and not supported."
    return s


def _recommendations(inv: Inv, supported: list[dict]) -> list[dict]:
    """Next steps tied to the findings that support them. They ask to confirm, never to act on an assumed cause."""
    k = inv.kpi
    recs, seen = [], set()

    def add(theme: str, h: dict, text: str, validate: str) -> None:
        if theme in seen:
            return
        seen.add(theme)
        c = h["confidence"]
        impact = abs(h.get("share_pct") or 0)
        prio = "High" if c["score"] >= C.HIGH and impact >= 40 else "Medium" if c["score"] >= C.MEDIUM or impact >= 25 else "Low"
        recs.append({"id": f"R-{len(recs) + 1}", "theme": theme, "text": text, "priority": prio, "confidence": {"score": c["score"], "label": c["label"]}, "evidence": [h["id"]],
                     "how_to_validate": validate, "rationale": h["summary"]})

    for h in [x for x in supported if x["confidence"]["score"] >= 0.55 or x.get("sharp")]:   # findings the data supports reasonably well, plus sharp coincidences to check
        kd = h["kind"]
        if kd == "segment" and h["id"].endswith("-1"):
            add(f"segment-{h['dimension']}", h, f"Review {humanize(h['dimension'])} “{h['group']}” first: it holds {abs(h['share_pct']):.0f}% of the change. Check what changed there (pricing, stock, staffing, campaigns, how orders are recorded).",
                f"Compare it with the same period last year and with a similar {humanize(h['dimension'])} that did not move. A difference points to a local factor; the same pattern everywhere points elsewhere.")
        elif kd == "segment_pair":
            add("pair", h, f"Look at {h['title']} specifically: it is the largest single combination in the change.", "Check whether that combination changed in volume, price or mix, and whether it is simply a large combination.")
        elif kd == "breadth":
            if "broad-based" in h["summary"]:   # a concentrated change is already covered by the segment recommendation
                add("breadth", h, "The change is spread across most segments, so look for something affecting the whole business (season, price list, tracking or reporting changes).",
                    "Check whether other KPIs or other data sources show the same movement over the same dates.")
        elif kd == "outlier":
            add("outlier", h, f"Confirm the {H.TOP_ROWS} largest rows in each period are real before reading the change: they account for a large part of it.", "Ask the people who handled those orders; check for duplicates, test orders, mis-keyed amounts or one-time deals.")
        elif kd == "coverage":
            add("coverage", h, "Check data completeness for these periods before acting: the number of days with data differs.", "Compare with the source system's day-by-day totals; confirm whether the missing days are closures or an export gap.")
        elif kd == "volume_price":
            lead_volume = "volume" in h["title"].lower().split(" than ")[0] or h.get("count_leads") is True
            add("volume-price", h, ("Look at demand and volume: orders, traffic, availability and sales capacity." if lead_volume else "Review discounting, the price list and the product mix sold."),
                "Compare the same measures for earlier periods; check whether a pricing or promotion decision coincides with the change.")
        elif kd == "baseline":
            add("baseline", h, f"Check what was unusual about {inv.prev} before treating the change as a new problem: the current period looks normal against its history.", "Look for one-off deals, promotions, catch-up deliveries or reporting changes in the earlier period.")
        elif kd == "seasonal":
            add("seasonal", h, "Treat this as a seasonal step before reacting: compare with last year's plan and results for the same months.", "Check the seasonal plan or last year's commentary for the same swing.")
        elif kd == "trend":
            add("trend", h, f"Look for something structural that changed around {inv.cur}: pricing, product range, channels, customers or tracking.", "Use a controlled comparison (a segment that was not affected) rather than the trend line alone.")
        elif kd == "association" and h.get("sharp"):
            col = humanize(h.get("column", "this measure"))
            add(f"assoc-{col}", h, f"Check whether the average {col} was changed on purpose this period: it moved far outside its normal range just as {k.label.lower()} changed. This is a lead to check, not a conclusion.",
                f"Find out whether a decision or promotion changed {col}, then compare segments that were and were not affected. Do not conclude from timing alone.")
        elif kd == "association":
            col = humanize(h.get("column", "this measure"))
            add(f"assoc-{col}", h, f"Test whether {col} really influences {k.label.lower()}: it moves together with it, which is not proof that it does.",
                f"Compare segments or periods with different {col} but otherwise similar conditions, or change {col} deliberately in one place and watch {k.label.lower()}. Do not act on the association alone.")
    recs.sort(key=lambda r: ({"High": 0, "Medium": 1, "Low": 2}[r["priority"]], -r["confidence"]["score"]))
    for n, r in enumerate(recs[:5], 1):
        r["id"] = f"R-{n}"
    return recs[:5]


def _statements(inv: Inv, change: dict, findings: list[dict], ver: dict) -> list[dict]:
    """Sentences for the story agent. Numbers come only from verified facts (fb.text), wording only from the evidence level."""
    fb, kf, k = inv.fb, inv.kf, inv.kpi
    d = "fell" if change["change"] < 0 else "rose"
    unusual = change["status"] in ("notable", "expected_seasonal") or (change.get("z") is not None and abs(change["z"]) >= 2.5)
    if change["measure"] == "pp":
        head = f"{k.label} {d} by {fb.absolute(kf['delta'])} percentage points from {inv.prev} ({fb.text(kf['p0'])}) to {inv.cur} ({fb.text(kf['p1'])})"
    else:
        head = f"{k.label} {d} by {fb.absolute(kf['delta'])} ({fb.text(kf['pct'], True)}) from {inv.prev} ({fb.text(kf['p0'])}) to {inv.cur} ({fb.text(kf['p1'])})"
    head += ", which is larger than its normal period-to-period swings." if unusual else ", which is within its normal period-to-period swings."
    out = [stmt(head, [kf["p0"], kf["p1"], kf["delta"]] + ([kf["pct"]] if change["measure"] != "pp" else []), "what")]
    for h in [x for x in findings if x["verdict"] == "supported"][:3]:
        if h["kind"] == "segment" and len(h["facts"]) >= 4:
            sh, amount = h["facts"][-1], h["facts"][-2]
            out.append(stmt(f"{h['title']} accounts for {fb.absolute(sh)} of the change ({fb.text(amount, True)}). This shows where the change sits, not why it happened.", [amount, sh], "why"))
        elif h["kind"] == "outlier" and len(h["facts"]) == 3:
            out.append(stmt(f"Without the {H.TOP_ROWS} largest rows in each period the change would be {fb.text(h['facts'][2], True)} instead of {fb.text(kf['delta'], True)}.", [h["facts"][2], kf["delta"]], "why"))
        elif h["kind"] == "coverage" and len(h["facts"]) == 4:
            out.append(stmt(f"The periods have {fb.text(h['facts'][1])} and {fb.text(h['facts'][0])} days with data; that difference accounts for {fb.text(h['facts'][2], True)} of the change.", [h["facts"][0], h["facts"][1], h["facts"][2]], "why"))
        elif h["kind"] == "association" and len(h["facts"]) == 3:
            col = humanize(h["column"])
            out.append(stmt(f"Average {col} changed by {fb.text(h['facts'][2], True)} this period; across history it moves together with {k.label.lower()} (an association only, not evidence of cause).", [h["facts"][2]], "why"))
    return [{**s, "text": L.scrub(s["text"])} for s in out]


# ------------------------------------------------------------------------------------------------ public entry point
def run_rca(df: pd.DataFrame, table: str, dataset_name: str = "", mode: str = "standard", metric: str | None = None, grain: str | None = None, budget: Budget | None = None) -> dict:
    budget = budget or Budget()
    changes, dd, roles, scan = detect_changes(df, budget, grain, only=metric)
    base = {"title": f"Root cause investigation{' — ' + dataset_name if dataset_name else ''}", "dataset": dataset_name, "mode": mode, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "causal_note": L.CAUSAL_NOTE, "evidence_levels": L.EVIDENCE_LEVELS, "method": METHOD}
    if scan.get("error"):
        return jsonable({**base, "status": "unavailable", "message": scan["message"], "scan": {"changes": [], "kpis": [], "notable": 0}, "investigations": [], "facts": [], "verification": {}, "budget": budget.report(),
                         "headline": scan["message"], "language": {"checked": 0, "violations": []}, "explain": {"steps": [scan["message"]], "assumptions": [], "limitations": []}, "statements": []})
    steps = [f"Scanned {budget.used['kpis_scanned']} KPIs across {scan['complete_periods']} complete {scan['grain']} periods"]
    notable = [c for c in changes if c["status"] == "notable"]
    if metric:
        targets = [c for c in changes if c["kpi"] == metric][:1] or notable[:1]
    else:
        targets = notable
    targets = targets[: budget.max_kpis]
    skipped_targets = max(0, len(notable) - len(targets)) if not metric else 0
    if skipped_targets:
        budget.note(f"{skipped_targets} further notable change(s) not investigated: KPI limit of {budget.max_kpis}")
    inv_results = []
    for i, c in enumerate(targets, 1):
        if not budget.time_ok(f"investigation of {c['label']}"):
            break
        budget.spend("kpis_investigated")
        budget.window(max(6, budget.max_hypotheses // max(1, len(targets))))
        inv_results.append(_investigate(c, i, dd, roles, scan, table, mode, budget, forced=bool(metric) and c["status"] != "notable"))
    info = scan.pop("_info", None)
    scan.pop("_per", None)
    scan.pop("_kpis", None)
    incomplete = next((c["incomplete_latest"] for c in changes if c.get("incomplete_latest")), None)
    warnings = []
    if incomplete:
        warnings.append(f"The latest period ({incomplete['period']}) has data for only {incomplete['days']} of {incomplete['of']} days, so it was not compared. A drop there would mostly reflect missing days.")
    if info is not None and not info["complete"].all() and not incomplete:
        warnings.append("Some earlier periods are incomplete and were excluded from comparisons.")
    n_notable = len(notable)
    expected = [c for c in changes if c["status"] == "expected_seasonal"]
    if inv_results:
        head = f"{n_notable} KPI(s) changed by more than their normal variation; {len(inv_results)} investigated."
    elif expected:
        head = f"No KPI changed unusually: {len(expected)} large move(s) match the normal seasonal pattern."
    else:
        head = "No KPI changed by more than its normal period-to-period variation, so there is nothing to explain."
    if metric and inv_results and inv_results[0]["forced"]:
        head = f"You asked about {inv_results[0]['label']}: its latest change is within normal variation, but it was investigated as requested."
    facts = [f for r in inv_results for f in r["facts"]]
    ver = {k: v for r in inv_results for k, v in r["verification"].items()}
    statements = [s for r in inv_results for s in r["statements"]]
    # language guard over every sentence shown to the reader
    texts = [head] + [r["summary"] for r in inv_results] + [h["summary"] for r in inv_results for h in r["findings"] + r["ruled_out"]] + [x["text"] for r in inv_results for x in r["recommendations"]] + [s["text"] for s in statements]
    violations = [{"text": t[:160], "phrases": L.check(t)} for t in texts if L.check(t)]
    steps += [s for r in inv_results for s in r["steps"]]
    budget_report = budget.report()
    steps.append(f"Budget: {budget_report['elapsed_seconds']}s of {budget.max_seconds:g}s; " + ("complete" if budget_report["complete"] else "stopped early: " + "; ".join(budget_report["truncated"])))
    return jsonable({**base, "status": "ok", "headline": head, "warnings": warnings,
                     "scan": {**{k: v for k, v in scan.items()}, "changes": [{kk: vv for kk, vv in c.items()} for c in changes], "notable": n_notable, "expected_seasonal": len(expected)},
                     "investigations": inv_results, "statements": statements, "facts": facts, "verification": ver, "verified_all": all(v.get("verified") for v in ver.values()) if ver else True,
                     "budget": budget_report, "language": {"checked": len(texts), "violations": violations},
                     "explain": {"steps": steps, "assumptions": ["A period counts as complete when at least 80% of its days have data.", "Normal variation is estimated from the KPI's own earlier period-to-period changes (median / MAD).",
                                                                   "Segments are the categorical columns found in the data; text columns with too many distinct values are skipped."],
                                 "limitations": ["Findings describe the data you uploaded. Anything not in the data (a competitor, weather, a campaign) cannot be found.", "Contribution and association are not causation.",
                                                 "Short histories make statistical tests less reliable; confidence reflects that."]}})
