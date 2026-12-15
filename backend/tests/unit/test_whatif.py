"""What-if projection maths, validation, baseline windows, history-based presets and insights."""
import math

import numpy as np
import pandas as pd
import pytest

from backend.app.analytics import whatif as w
from backend.app.core.exceptions import AppError


def frame(months: int = 12, cost: bool = True, qty: bool = True, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    d = pd.DataFrame({"order_date": pd.date_range("2024-01-01", periods=months * 10, freq="3D")[: months * 10]})
    d["units"] = rng.integers(5, 15, len(d))
    d["revenue"] = d["units"] * 20.0
    d["cost"] = d["revenue"] * 0.6
    d["region"] = rng.choice(["N", "S"], len(d))
    return d.drop(columns=[c for c, keep in (("cost", cost), ("units", qty)) if not keep])


A = w.clean_assumptions


def test_no_change_reproduces_actuals():
    p = w.project(1000.0, 600.0, 50.0, A({}))
    assert p["revenue"] == pytest.approx(1000) and p["cost"] == pytest.approx(600) and p["profit"] == pytest.approx(400)
    assert p["margin"] == pytest.approx(40) and p["quantity"] == pytest.approx(50)


def test_price_increase_without_demand_reaction():
    p = w.project(1000.0, 600.0, 50.0, A({"price_pct": 10}))
    assert p["revenue"] == pytest.approx(1100) and p["cost"] == pytest.approx(600) and p["profit"] == pytest.approx(500)


def test_elasticity_reduces_volume_and_variable_cost():
    p = w.project(1000.0, 600.0, 50.0, A({"price_pct": 10, "elasticity": -1}))
    vf = 1 + (-1) * 0.10                      # 0.9
    assert p["volume_factor"] == pytest.approx(vf) and p["quantity"] == pytest.approx(45)
    assert p["revenue"] == pytest.approx(1000 * 1.1 * 0.9) and p["cost"] == pytest.approx(600 * 0.9)


def test_fixed_cost_share_does_not_scale_with_volume():
    p = w.project(1000.0, 600.0, None, A({"volume_pct": -50, "fixed_cost_pct": 50}))
    assert p["cost"] == pytest.approx(600 * (0.5 * 0.5 + 0.5))


def test_operating_cost_change_applies_to_all_costs():
    assert w.project(1000.0, 600.0, None, A({"cost_pct": 10}))["cost"] == pytest.approx(660)


def test_discount_with_reach_and_volume_response():
    a = A({"discount_pct": 20, "discount_reach_pct": 50, "elasticity": -2})
    pf, vf = w.factors(a)
    assert pf == pytest.approx(0.9) and vf == pytest.approx(1 + (-2) * (0.9 - 1))
    assert w.project(1000.0, 600.0, None, a)["revenue"] == pytest.approx(1000 * 0.9 * 1.2)


def test_volume_never_negative_and_margin_none_on_zero_revenue():
    p = w.project(1000.0, 600.0, 10.0, A({"volume_pct": -100}))
    assert p["revenue"] == 0 and p["quantity"] == 0 and p["margin"] is None and p["profit"] == pytest.approx(-0.0 - 600 * 0.0)
    assert w.factors(A({"price_pct": 100, "elasticity": -10}))[1] == 0.0


def test_no_cost_means_no_profit_keys():
    p = w.project(1000.0, None, None, A({"price_pct": 5}))
    assert "profit" not in p and "margin" not in p and p["revenue"] == pytest.approx(1050)


@pytest.mark.parametrize("bad", [{"price_pct": -91}, {"price_pct": 501}, {"volume_pct": -101}, {"cost_pct": -51}, {"discount_pct": 100}, {"discount_pct": -1},
                                 {"discount_reach_pct": 101}, {"elasticity": 11}, {"fixed_cost_pct": 101}, {"price_pct": float("nan")}, {"volume_pct": float("inf")}])
def test_out_of_range_assumptions_rejected(bad):
    with pytest.raises(AppError):
        A(bad)


def test_unknown_and_non_numeric_assumptions_rejected():
    with pytest.raises(AppError, match="Unknown"):
        A({"profit_pct": 1})
    with pytest.raises(AppError, match="number"):
        A({"price_pct": "abc"})


def test_prepare_totals_and_window():
    df = frame()
    full = w.prepare(df, None, None, None, None, "all")
    assert full["revenue"] == pytest.approx(df.revenue.sum()) and full["cost"] == pytest.approx(df.cost.sum()) and full["quantity"] == df.units.sum()
    last3 = w.prepare(df, None, None, None, None, "last_3")
    months = sorted(df.order_date.dt.to_period("M").unique())[-3:]
    sub = df[df.order_date.dt.to_period("M").isin(months)]
    assert last3["revenue"] == pytest.approx(sub.revenue.sum()) and last3["scope"] == "last 3 months"
    assert [s["period"] for s in full["series"]] == [str(p) for p in sorted(df.order_date.dt.to_period("M").unique())]


def test_prepare_validation():
    df = frame()
    with pytest.raises(AppError, match="numeric"):
        w.prepare(df, "region", None, None, None, "all")
    with pytest.raises(AppError, match="Unknown column"):
        w.prepare(df, "nope", None, None, None, "all")
    with pytest.raises(AppError, match="not a date"):
        w.prepare(df, None, None, None, "revenue", "all")
    with pytest.raises(AppError, match="baseline period"):
        w.prepare(df, None, None, None, None, "decade")
    with pytest.raises(AppError, match="date column"):
        w.prepare(df.drop(columns="order_date"), None, None, None, None, "last_3")
    neg = df.assign(revenue=-df.revenue)
    with pytest.raises(AppError, match="positive"):
        w.prepare(neg, None, None, None, None, "all")


def test_missing_values_excluded_pairwise_with_note():
    df = frame()
    df.loc[:4, "cost"] = None
    b = w.prepare(df, None, None, None, None, "all")
    ok = df.dropna(subset=["revenue", "cost"])
    assert b["revenue"] == pytest.approx(ok.revenue.sum()) and any("missing" in n for n in b["notes"])


def test_baseline_without_cost_explains_why():
    r = w.baseline(frame(cost=False), None, None, None, None, "all")
    assert "profit" not in r["actual"] and any("No cost column" in n for n in r["notes"])


def test_suggest_uses_history_and_is_directional():
    s = w.baseline(frame(), None, None, None, None, "all")["suggest"]
    assert s["derived_from_history"] and s["worst"]["volume_pct"] < 0 < s["best"]["volume_pct"]
    assert s["worst"]["cost_pct"] > 0 > s["best"]["cost_pct"] and s["worst"]["price_pct"] < 0 < s["best"]["price_pct"]
    assert s["expected"] == {}
    short = w.baseline(frame(months=2), None, None, None, None, "all")["suggest"]
    assert not short["derived_from_history"] and "default" in short["basis"]


def _three(df):
    sc = [{"name": "Worst", "kind": "worst", "assumptions": {"price_pct": -5, "volume_pct": -10, "cost_pct": 8, "discount_pct": 5}},
          {"name": "Expected", "kind": "expected", "assumptions": {"price_pct": 3, "elasticity": -1}},
          {"name": "Best", "kind": "best", "assumptions": {"price_pct": 6, "volume_pct": 10, "cost_pct": -3}}]
    return w.simulate(df, sc)


def test_simulate_ordering_and_deltas():
    df = frame()
    r = _three(df)
    prof = {s["kind"]: s["projected"]["profit"] for s in r["scenarios"]}
    assert prof["worst"] < prof["expected"] < prof["best"]
    s = r["scenarios"][2]
    assert s["delta"]["profit"] == pytest.approx(s["projected"]["profit"] - r["actual"]["profit"])
    assert s["margin_delta_pts"] == pytest.approx(s["projected"]["margin"] - r["actual"]["margin"])
    assert len(s["monthly"]) == 12 and sum(m["revenue"] for m in s["monthly"]) == pytest.approx(s["projected"]["revenue"])


def test_simulate_validation():
    df = frame()
    with pytest.raises(AppError, match="at least one"):
        w.simulate(df, [])
    with pytest.raises(AppError, match="At most"):
        w.simulate(df, [{"name": str(i)} for i in range(6)])
    with pytest.raises(AppError, match="unique"):
        w.simulate(df, [{"name": "A"}, {"name": "a"}])
    with pytest.raises(AppError, match="between"):
        w.simulate(df, [{"name": "A", "assumptions": {"price_pct": 9999}}])


def test_sensitivity_ranks_by_swing_and_break_even():
    s = w.sensitivity(1000.0, 600.0, None, A({}))
    assert [r["swing"] for r in s] == sorted((r["swing"] for r in s), reverse=True)
    assert s[0]["driver"] in ("price_pct", "cost_pct")
    a = A({"price_pct": -5, "cost_pct": 5})
    be = w.break_even_volume(1000.0, 600.0, a)
    assert be is not None
    a2 = {**a, "volume_pct": be}
    assert w.project(1000.0, 600.0, None, a2)["profit"] == pytest.approx(400, rel=1e-6)
    assert w.break_even_volume(1000.0, None, a) is None


def test_insights_cover_risks_and_cautions():
    r = w.simulate(frame(), [{"name": "Worst", "kind": "worst", "assumptions": {"price_pct": -30, "volume_pct": -40, "cost_pct": 40}},
                             {"name": "Expected", "kind": "expected", "assumptions": {"price_pct": 10, "discount_pct": 5}},
                             {"name": "Best", "kind": "best", "assumptions": {"price_pct": 10}}])
    kinds = {i["kind"] for i in r["insights"]}
    assert {"finding", "range", "risk", "driver", "caution", "recommendation"} <= kinds
    assert any("loss" in i["text"] for i in r["insights"] if i["kind"] == "risk")


def test_narrative_falls_back_without_llm():
    r = w.simulate(frame(), [{"name": "Expected", "kind": "expected", "assumptions": {"price_pct": 2}}])
    text, ai = w.narrate(r)
    assert not ai and text.startswith("Against actual profit of") and "Expected" in text and text.count(".") <= 6


def test_money_formatting_modes():
    assert w._fmt(1234567) == "1.23M" and w._fmt(-950) == "-950" and w._fmt(None) == "n/a"
    assert w._fmt(1234567, "indian") == "12.35 L" and w._fmt(25_000_000, "inr") == "₹2.50 Cr" and w._fmt(12.34, pct=True) == "12.3%"
    assert math.isclose(w.factors(A({}))[0], 1.0)
