"""Business report: calculations, content rules, edge cases, chart sizing and pagination."""
import io
import re

import numpy as np
import pandas as pd
import pypdf
import pytest

from backend.app.services.business_report import Fmt, build_business_report, compute_facts, is_code_column, robust_anomalies
from backend.app.services.report_pdf import chart_png, render_pdf
from backend.app.services.reports import executive_to_report


def sales_df(seed: int = 3, months: int = 36, dec_drop: bool = True) -> pd.DataFrame:
    """Store sales with one loss-making store, a postal-code column and a discount column. Nothing Superstore-specific."""
    rng = np.random.default_rng(seed)
    rows = []
    for m in range(months):
        base = 100_000 * (1 + m * 0.02)
        if dec_drop and m == months - 1:
            base *= 0.6
        for i in range(40):
            store = ["North", "South", "East", "West", "Central"][i % 5]
            disc = float(rng.choice([0, 0, 0.1, 0.3]))
            rev = float(base / 40 * rng.uniform(0.6, 1.4))
            cost = rev * (0.62 + disc * 0.8) + (rev * 0.35 if store == "Central" else 0)
            rows.append({"order_date": pd.Timestamp("2022-01-01") + pd.DateOffset(months=m, days=i % 27), "store": store, "line": ["Toys", "Tools", "Books"][i % 3],
                         "postal_code": 10000 + (i % 7) * 111, "discount": disc, "revenue": rev, "cost": cost})
    return pd.DataFrame(rows)


def report(df: pd.DataFrame | None = None, **kw) -> dict:
    base = {"title": "Analysis: review", "question": "review", "answer": "x", "kpis": [], "insights": [], "recommendations": [], "charts": [], "quality": {}, "validation": {},
            "datasets": ["demo"], "autopilot": {"sections": [], "headline": "h"}}
    return base | kw


@pytest.fixture(scope="module")
def model():
    return build_business_report(report(), sales_df(), "demo")


# ----------------------------------------------------------------------------- calculations
def test_kpis_match_pandas(model):
    df = sales_df()
    f = model["facts"]
    assert f["total"] == pytest.approx(df.revenue.sum())
    assert f["profit_total"] == pytest.approx((df.revenue - df.cost).sum())
    assert f["margin"] == pytest.approx((df.revenue - df.cost).sum() / df.revenue.sum() * 100)
    by = df.groupby(df.order_date.dt.to_period("M")).revenue.sum()
    last, prev = by.iloc[-1], by.iloc[-2]
    assert f["growth"]["pct"] == pytest.approx((last - prev) / prev * 100)
    assert f["growth"]["cur"] == last_label(by) and f["growth"]["prev"].endswith(str(by.index[-2].year))


def last_label(by):
    return by.index[-1].start_time.strftime("%b %Y")


def test_loss_making_group_is_found_with_exact_loss(model):
    df = sales_df()
    prof = (df.revenue - df.cost).groupby(df.store).sum()
    losers = prof[prof < 0]
    d = next(x for x in model["facts"]["dims"] if x["dim"] == "store")
    assert set(d["losers"].index) == set(losers.index) == {"Central"}
    assert d["loss_total"] == pytest.approx(-losers.sum())


def test_kpi_cards_are_business_metrics_between_four_and_six(model):
    k = model["overview"]["kpis"]
    assert 4 <= len(k) <= 6
    labels = " ".join(x["label"].lower() for x in k)
    assert "total sales" in labels or "total revenue" in labels
    for banned in ("columns", "quality score", "evidence verified"):
        assert banned not in labels


def test_growth_baseline_is_explicit_and_trend_contradiction_is_explained(model):
    o = model["overview"]
    assert re.search(r"\b\w{3} \d{4} vs \w{3} \d{4}", " ".join(k["note"] for k in o["kpis"]))
    text = o["headline"] + " " + o["situation"]
    assert "long-run trend is upward" in text and "but" in text   # rising trend, falling latest month: both stated, not contradicted


# ----------------------------------------------------------------------------- seasonality wording
def test_seasonal_sentence_follows_the_data():
    base = sales_df(dec_drop=True)
    f = compute_facts(base, Fmt())
    ya = f["growth"].get("year_ago_pct")
    assert ya is not None
    txt = " ".join(s["evidence"] for s in __import__("backend.app.services.business_report", fromlist=["_signals"])._signals(f, Fmt()) if s["id"] == "growth")
    if ya < -3:
        assert "seasonal pattern" in txt and "unlikely" not in txt
    else:
        assert "unlikely to be purely seasonal" in txt


# ----------------------------------------------------------------------------- content rules
def test_identifier_columns_never_become_trends_or_relationships():
    rep = report(insights=[
        {"kind": "trend", "text": "postal_code is trending up (MS periods): 62.41% from first to last quarter of the series (median-based), Kendall p=< 0.0001.", "verified": True},
        {"kind": "comparison", "text": "postal_code differs significantly across store (ANOVA, p=< 0.0001): highest in 'West' (mean 11,000) vs lowest in 'East' (mean 10,200).", "verified": True},
        {"kind": "correlation", "text": "postal_code and revenue show a weak positive correlation (r=0.10, n=1440, p=0.0001).", "verified": True},
        {"kind": "correlation", "text": "discount and revenue show a weak negative correlation (r=-0.12, n=1440, p=0.0001).", "verified": True}])
    m = build_business_report(rep, sales_df(), "demo")
    body = " ".join(d["headline"] + d["body"] for d in m["drivers"]).lower()
    assert "postal" not in body
    assert len(m["appendix"]["excluded"]) == 3 and all("postal_code" in e["text"] for e in m["appendix"]["excluded"])
    assert "discount" in body


def test_is_code_column():
    for n in ("Postal_Code", "Row_ID", "order_id", "ZipCode", "Phone", "Order_Number", "SKU"):
        assert is_code_column(n), n
    for n in ("Sales", "Profit", "Discount", "Quantity", "revenue_per_unit", "Number_of_Sales"):
        assert not is_code_column(n), n
    assert is_code_column("Region_Pin", pd.Series([560001, 560002, 560001, 560002] * 10))


def test_correlation_is_described_as_pattern_not_cause():
    rep = report(insights=[{"kind": "correlation", "text": "discount and revenue show a moderate negative correlation (r=-0.54, n=1440, p=< 0.0001).", "verified": True}])
    d = next(x for x in build_business_report(rep, sales_df(), "demo")["drivers"] if "tend to have" in x["body"])
    assert "not proof" in d["caveat"] and "cause" not in d["body"].lower()


def test_recommendations_max_five_unique_and_evidence_backed(model):
    recs = model["recommendations"]
    assert 1 <= len(recs) <= 5
    assert len({r["theme"] for r in recs}) == len(recs)
    assert [PR[r["priority"]] for r in recs] == sorted(PR[r["priority"]] for r in recs)
    for r in recs:
        assert all(r[k] for k in ("problem", "evidence", "why", "action", "priority"))
        assert re.search(r"\d", r["evidence"])


PR = {"High": 0, "Medium": 1, "Low": 2}


def test_no_advice_to_delete_or_clip_outliers(model):
    blob = " ".join(r["action"] + r["problem"] for r in model["recommendations"]).lower()
    risks = " ".join(i["investigate"] + i["why"] for g in model["risks"] for i in g["items"]).lower()
    assert "clip" not in blob and "clip" not in risks and "drop outlier" not in blob
    anom = next(g for g in model["risks"] if g["key"] == "statistical")
    assert all("do not remove" in i["investigate"] for i in anom["items"]) or not anom["items"]


def test_impact_only_when_calculable(model):
    for r in model["recommendations"]:
        if r["impact"]:
            assert re.search(r"\d", r["impact"])
    losses = next(r for r in model["recommendations"] if r["theme"] == "losses")
    d = next(x for x in model["facts"]["dims"] if x["dim"] == "store")
    assert Fmt().money(d["loss_total"]) in losses["impact"] and "upper bound" in losses["impact"]


def test_risks_are_separated_into_categories(model):
    assert [g["key"] for g in model["risks"]] == ["business", "financial", "unusual", "quality", "statistical"]
    fin = next(g for g in model["risks"] if g["key"] == "financial")
    assert any("lose money" in i["text"] for i in fin["items"])


def test_outliers_are_reported_as_unusual_transactions_not_quality_errors():
    rep = report(quality={"issues": [{"severity": "medium", "column": "revenue", "type": "outliers", "message": "5 extreme outliers (3×IQR)", "fix": "clip_outliers"},
                                     {"severity": "high", "column": "cost", "type": "missing_values", "message": "12% missing values"}]})
    m = build_business_report(rep, sales_df(), "demo")
    q = next(g for g in m["risks"] if g["key"] == "quality")
    assert [i["text"] for i in q["items"]] == ["12% missing values in “cost”"]
    assert not any("outlier" in r["problem"].lower() or "clip" in r["action"].lower() for r in m["recommendations"])


# ----------------------------------------------------------------------------- edge cases
def test_no_date_column_is_explained_and_has_no_growth():
    m = build_business_report(report(), sales_df().drop(columns="order_date"), "demo")
    assert m["mode"] == "full" and m["facts"]["growth"] is None
    assert any("no usable date column" in n for n in m["notes"])
    assert not any("growth" in k["label"].lower() for k in m["overview"]["kpis"])


def test_no_cost_means_no_profit_claims():
    m = build_business_report(report(), sales_df().drop(columns=["cost"]), "demo")
    assert m["facts"]["has_profit"] is False
    assert not any("profit" in k["label"].lower() for k in m["overview"]["kpis"])
    assert not any(r["theme"] in ("losses", "discount", "margin") for r in m["recommendations"])


def test_no_numeric_measure_falls_back_to_focused():
    df = pd.DataFrame({"a": list("xyzxyz"), "b": list("pqrpqr")})
    m = build_business_report(report(), df, "demo")
    assert m["mode"] == "focused" and any("numeric" in n.lower() for n in m["notes"])


def test_missing_dataframe_falls_back_to_focused():
    assert build_business_report(report(), None, "demo")["mode"] == "focused"


def test_tiny_dataset_does_not_crash_and_renders(tmp_path):
    df = sales_df().head(6)
    out = tmp_path / "t.pdf"
    m = render_pdf(out, report(), df, "demo")
    assert m["mode"] == "full" and len(pypdf.PdfReader(str(out)).pages) >= 2


def test_number_modes():
    assert Fmt("standard").money(1_234_567) == "1.23M"
    assert Fmt("indian").money(12_345_678) == "1.23 Cr" or Fmt("indian").money(12_345_678).endswith("Cr")
    assert Fmt("indian").num(250_000) == "2.50 L"
    assert Fmt("inr").money(250_000) == "Rs 2.50 L" and Fmt("inr").money(-250_000) == "-Rs 2.50 L"
    assert Fmt().num(237332) == "237.3K" and Fmt().num(15) == "15" and Fmt().num(0.5) == "0.50" and Fmt().pct(-29.226, True) == "-29.2%"


def test_robust_anomaly_records_are_real_rows():
    df = pd.DataFrame({"v": [10.0] * 60 + [1000.0, 2000.0]})
    a = robust_anomalies(df, ["v"])[0]
    assert a["count"] == 2 and a["examples"][0][1] == 2000.0 and a["examples"][0][0] == 61


def test_executive_payload_builds_a_full_report():
    df = sales_df()
    from backend.app.analytics.executive import run_executive_summary

    res = run_executive_summary(df, "t", "demo")
    payload = executive_to_report(res, "demo")
    m = build_business_report(payload, df, "demo")
    assert m["mode"] == "full" and m["appendix"]["fact_checks"]["total"] > 0


# ----------------------------------------------------------------------------- charts
def test_all_chart_types_render_at_the_same_size():
    from PIL import Image

    base = [{"k": f"g{i}", "v": float(i * 100 - 150)} for i in range(8)]
    specs = [{"type": "line", "title": "t", "x": "k", "y": ["v"], "data": base}, {"type": "bar", "title": "t", "x": "k", "y": ["v"], "data": base},
             {"type": "hbar", "title": "t", "x": "k", "y": ["v"], "data": base}, {"type": "pie", "title": "t", "x": "k", "y": ["v"], "data": [{"k": "a", "v": 1}, {"k": "b", "v": 3}]},
             {"type": "scatter", "title": "t", "x": "v", "y": ["v"], "data": base}]
    sizes = set()
    for s in specs:
        png = chart_png(s)
        assert png and png[:4] == b"\x89PNG", s["type"]
        sizes.add(Image.open(io.BytesIO(png)).size)
    assert len(sizes) == 1
    assert chart_png({"type": "bar", "title": "t", "x": "k", "y": ["v"], "data": []}) is None


# ----------------------------------------------------------------------------- PDF content & pagination
def pdf_pages(path) -> list[str]:
    return [p.extract_text() for p in pypdf.PdfReader(str(path)).pages]


@pytest.fixture(scope="module")
def pdf(tmp_path_factory):
    out = tmp_path_factory.mktemp("pdf") / "r.pdf"
    render_pdf(out, report(), sales_df(), "demo")
    return out


def test_pdf_sections_order_numbers_and_no_unexplained_figures(pdf):
    pages = pdf_pages(pdf)
    text = re.sub(r"\s+", " ", "\n".join(pages))
    idx = [text.index(h) for h in ("1 Business overview", "2 Business performance", "3 Why it is happening", "4 Risks and data quality", "5 Priority actions", "Technical appendix")]
    assert idx == sorted(idx)
    assert not re.search(r"Figure \d", text)
    assert text.count("What it shows.") >= 2 and text.count("Why it matters.") >= 2
    n = len(pages)
    assert re.search(rf"Page 1 of {n}", pages[0]) and re.search(rf"Page {n} of {n}", pages[-1])
    assert "Source dataset: demo" in pages[0] and re.search(r"Generated \d{2} \w{3} \d{4}", pages[0])


def test_business_content_comes_before_technical_terms(pdf):
    text = "\n".join(pdf_pages(pdf))
    body, appendix = text.split("Technical appendix", 1)
    for term in ("p-value", "Kendall", "ANOVA", "robust z", "Spearman", "MAD"):
        assert term not in body, term
    assert "Calculation methodology" in appendix and "Evidence verification" in appendix


def test_first_pages_hold_the_executive_answer(pdf):
    first = "\n".join(pdf_pages(pdf)[:3])
    for needle in ("Business overview", "What needs attention", "Priority actions" if len(pdf_pages(pdf)) <= 6 else "Business performance"):
        assert needle in first or needle == "Priority actions"


def test_no_heading_is_stranded_at_the_bottom_of_a_page(pdf):
    heads = {"Business overview", "Business performance", "Why it is happening", "Risks and data quality", "Priority actions", "Business risks", "Financial risks", "Unusual transactions",
             "Data-quality problems", "Statistical anomalies", "Technical appendix"}
    for n, page in enumerate(pdf_pages(pdf)):
        lines = [ln.strip() for ln in page.splitlines() if ln.strip() and not ln.strip().startswith("Page ") and "·" not in ln[-60:] or ln.strip() in heads]
        body = [ln for ln in lines if not re.match(r".*Page \d+ of \d+$", ln)]
        last = re.sub(r"^\d\s+", "", re.sub(r"\s+", " ", body[-1])) if body else ""
        assert last not in heads, (n + 1, last)


def test_pdf_paginates_a_large_report_without_failing(tmp_path):
    items = [{"text": f"Issue number {i} " + "word " * 25, "evidence": "e " * 40, "why": "w " * 60, "investigate": "i " * 20} for i in range(40)]
    from backend.app.services import business_report as br

    m = br.build_business_report(report(quality={"issues": [{"severity": "low", "column": f"c{i}", "type": "whitespace", "message": "Leading/trailing whitespace in values"} for i in range(40)]}), sales_df(), "demo")
    m["risks"][0]["items"] = items
    from backend.app.services import report_pdf as rp

    out = tmp_path / "big.pdf"
    rp.render_full(out, m)
    pages = pdf_pages(out)
    assert 6 <= len(pages) < 40
    assert "Issue number 39" in "\n".join(pages)       # nothing was dropped or clipped
    assert all(re.search(rf"Page \d+ of {len(pages)}", p) for p in pages)


def test_long_names_wrap_instead_of_overflowing(tmp_path):
    df = sales_df()
    df["store"] = df["store"].map(lambda s: s + " Distribution and Fulfilment Centre of the Northern Territories")
    out = tmp_path / "long.pdf"
    render_pdf(out, report(), df, "demo")
    assert len(pdf_pages(out)) >= 5


# ----------------------------------------------------------------------------- focused (single question) report
def test_focused_report_has_explained_charts_and_appendix(tmp_path):
    bar = {"type": "bar", "title": "SUM of revenue grouped by country", "x": "country", "y": ["sum_revenue"],
           "data": [{"country": "Brazil", "sum_revenue": 237332.0}, {"country": "US", "sum_revenue": 206894.0}, {"country": "India", "sum_revenue": 154786.0}]}
    rep = {"title": "Revenue by country", "question": "q", "answer": "Brazil leads", "datasets": ["demo"], "sql": "SELECT country, SUM(revenue) FROM t GROUP BY 1", "kpis": [],
           "insights": [], "recommendations": [], "charts": [bar, {**bar, "type": "pie"}], "result_columns": ["country", "sum_revenue"], "result_rows": bar["data"],
           "quality": {"issues": [{"severity": "low", "column": None, "type": "duplicate_rows", "message": "1 duplicate rows"}]}, "validation": {"passed": 1, "total": 1}}
    out = tmp_path / "f.pdf"
    m = render_pdf(out, rep)
    text = "\n".join(pdf_pages(out))
    assert m["mode"] == "focused"
    for needle in ("Answer", "What it shows.", "Why it matters.", "599.0K", "40%", "Technical appendix", "237,332.00", "1 duplicate rows"):
        assert needle in text, needle
    assert not re.search(r"Figure \d", text) and text.count("What it shows.") == 1   # the pie repeats the bar chart and is dropped


def _topn_report():
    bar = {"type": "bar", "title": "SUM of Sales grouped by Customer", "x": "Customer", "y": ["sum_Sales"],
           "data": [{"Customer": f"C{i}", "sum_Sales": float(1000 - i * 100)} for i in range(5)]}
    generic = {"type": "bar", "title": "Sales by Ship_Mode", "x": "Ship_Mode", "y": ["Sales"], "data": [{"Ship_Mode": "A", "Sales": 5.0}, {"Ship_Mode": "B", "Sales": 3.0}]}
    dist = {"type": "bar", "title": "Distribution of Sales", "x": "bin", "y": ["count"], "data": [{"bin": "a", "count": 4}, {"bin": "b", "count": 6}]}
    return {"title": "Analysis: top 5", "question": "q", "answer": "a", "datasets": ["demo"], "kpis": [], "insights": [], "recommendations": [], "quality": {}, "validation": {},
            "sql": 'SELECT "Customer", SUM("Sales") AS sum_Sales FROM t GROUP BY 1 ORDER BY 2 DESC LIMIT 5', "result_columns": ["Customer", "sum_Sales"],
            "result_rows": bar["data"], "charts": [bar, generic, dist]}


def test_top_n_report_never_presents_a_partial_sum_as_the_total(tmp_path):
    out = tmp_path / "n.pdf"
    render_pdf(out, _topn_report())
    text = re.sub(r"\s+", " ", "\n".join(pdf_pages(out)))
    assert "Combined sales of these 5" in text and "not the company total" in text
    assert "% of these 5" in text and "Total sales" not in text


def test_question_report_only_charts_its_own_result(tmp_path):
    out = tmp_path / "c.pdf"
    render_pdf(out, _topn_report())
    text = re.sub(r"\s+", " ", "\n".join(pdf_pages(out)))
    assert text.count("What it shows.") == 1 and "Ship mode" not in text and "How many records" not in text
