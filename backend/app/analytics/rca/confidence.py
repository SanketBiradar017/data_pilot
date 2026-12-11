"""Confidence that a factor *accounts for / is associated with* the observed change in the data.

It is deliberately NOT a probability of causation, and the scale reflects that: an association can never score above Medium,
nothing scores 100%, and failed robustness checks or a failed verification pull the score down. Every component is returned so the
number can be audited."""
from __future__ import annotations

import math

WEIGHTS = {"magnitude": 0.30, "evidence": 0.20, "robustness": 0.25, "data": 0.10, "verification": 0.15}
HIGH, MEDIUM = 0.75, 0.50
CAPS = {"association": 0.60, "statistical": 0.80, "accounting": 0.95, "data_check": 0.90}
MEANING = ("How strongly the data supports that this factor accounts for (or is associated with) the change. "
           "It is not the probability that this factor caused the change.")


def label(score: float) -> str:
    return "High" if score >= HIGH else "Medium" if score >= MEDIUM else "Low"


def _clip(x: float) -> float:
    return float(max(0.0, min(1.0, x)))


def _p_to_unit(p: float | None) -> float:
    """p = 0.1 -> 0, p = 0.001 -> 1 (log scale). A missing p-value gives a neutral 0.5."""
    if p is None:
        return 0.5
    return _clip(math.log10(0.1 / max(p, 1e-12)) / 2)


def _magnitude(h: dict) -> float:
    lvl, share, strength = h["evidence_level"], h.get("share_pct"), h.get("strength")
    if lvl == "association":
        return _clip(((strength or 0) - 0.3) / 0.5)
    if share is not None:
        return _clip(abs(share) / 60)
    if h["kind"] == "seasonal":
        return 0.8 if h["verdict"] == "supported" else 0.3
    if strength is not None:
        return _clip(abs(strength) / 4)
    return 0.3


def _evidence(h: dict) -> float:
    lvl = h["evidence_level"]
    if h["kind"] == "segment":
        # The arithmetic is exact, but a segment is only interesting if it moved out of proportion to its size and unusually for itself.
        lift = h.get("lift")
        lift_u = 0.5 if lift is None else _clip((lift - 1) / 2)
        ps = [t["q"] if t.get("q") is not None else t["p"] for t in h["tests"] if t.get("p") is not None]
        return 0.5 * lift_u + 0.5 * (_p_to_unit(min(ps)) if ps else 0.5)
    if lvl in ("accounting", "data_check"):
        return 1.0
    ps = [t.get("q") if t.get("q") is not None else t.get("p") for t in h["tests"] if t.get("p") is not None or t.get("q") is not None]
    if h["kind"] == "seasonal":
        return 0.8 if (h["data"].get("n_years") or 0) >= 2 else 0.4
    return _p_to_unit(min(ps)) if ps else 0.5


def _data(h: dict) -> float:
    d = h.get("data") or {}
    if h["kind"] in ("trend", "association"):
        return _clip((d.get("n_periods") or 0) / 12)
    n = max(d.get("rows_current") or 0, d.get("rows_previous") or 0)
    s = _clip(n / 50)
    cov = d.get("coverage_current"), d.get("coverage_previous")
    if None not in cov:
        s *= _clip(min(cov) / 0.9)
    return s


def apply_cap(h: dict, cap: float, reason: str) -> None:
    """Lower an already-scored hypothesis because of what another finding revealed about it."""
    c = h["confidence"]
    c["caps"] = [*c["caps"], {"reason": reason, "cap": cap}]
    if c["score"] > cap:
        c["score"], c["label"], c["capped_by"] = round(cap, 2), label(cap), reason


def score(h: dict, facts_verified: float, rows_min: int | None = None) -> dict:
    """Score one hypothesis. `facts_verified` is the fraction (0..1) of its cited numbers that re-computed correctly."""
    rob = h.get("robustness") or []
    comp = {"magnitude": _magnitude(h), "evidence": _evidence(h), "robustness": (sum(r["passed"] for r in rob) / len(rob)) if rob else 0.5, "data": _data(h),
            "verification": _clip(facts_verified)}
    raw = sum(WEIGHTS[k] * v for k, v in comp.items())
    caps = []

    def cap(reason: str, value: float) -> None:
        caps.append({"reason": reason, "cap": value})

    cap({"association": "an association is never proof of cause", "statistical": "a statistical pattern is not an explanation", "accounting": "no finding is certain",
         "data_check": "a data check shows what the rows contain, not why"}[h["evidence_level"]], CAPS[h["evidence_level"]])
    if h["kind"] == "segment":
        ps = [t["q"] if t.get("q") is not None else t["p"] for t in h["tests"] if t.get("p") is not None]
        if ps and min(ps) > 0.10:
            cap("the segment's own change is within its normal variation, after allowing for the number of segments tried", 0.60)
    if h["verdict"] == "inconclusive":
        cap("the test was inconclusive", 0.40)
    if rob and sum(r["passed"] for r in rob) / len(rob) <= 0.5:
        cap("at least half of the robustness checks failed", 0.45)
    elif rob and not all(r["passed"] for r in rob):
        cap("a robustness check failed", 0.70)
    dd = h.get("data") or {}
    # the larger period is the baseline the change is measured against; a collapsed segment legitimately has few rows now
    n = rows_min if rows_min is not None else max(dd.get("rows_current") or 0, dd.get("rows_previous") or 0)
    if n < 20:
        cap(f"only {n} rows behind this number", 0.50)
    if facts_verified < 1.0:
        cap("some numbers could not be independently verified", 0.30)
    final = min([raw] + [c["cap"] for c in caps])
    final = round(final, 2)
    binding = [c for c in caps if c["cap"] < raw + 1e-9]
    return {"score": final, "label": label(final), "components": {k: round(v, 2) for k, v in comp.items()}, "weights": WEIGHTS, "raw": round(raw, 2),
            "caps": caps, "capped_by": binding[0]["reason"] if binding and binding[0]["cap"] <= final + 1e-9 else None, "meaning": MEANING}
