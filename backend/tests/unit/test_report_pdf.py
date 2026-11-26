from backend.app.services.report_pdf import _pick_charts
from backend.app.services.reports import _num

BAR = {"type": "bar", "title": "SUM of revenue grouped by country", "x": "country", "y": ["sum_revenue"],
       "data": [{"country": "Brazil", "sum_revenue": 237332.0}, {"country": "US", "sum_revenue": 206894.0}, {"country": "India", "sum_revenue": 154786.0}]}
REPORT = {"sql": "SELECT country, SUM(revenue) FROM t GROUP BY 1", "charts": []}


def test_compact_numbers_use_correct_divisors():
    assert [_num(v) for v in (237332, 15, 9999, 12345, 1234567, 2.5e9, -45000)] == ["237.3K", "15", "9,999", "12.3K", "1.23M", "2.50B", "-45.0K"]


def test_repeated_and_unrelated_charts_are_dropped():
    pie = {**BAR, "type": "pie", "title": "Share of revenue by country"}
    dup = {**BAR, "title": "revenue by country", "y": ["revenue"], "data": [{"country": d["country"], "revenue": d["sum_revenue"]} for d in BAR["data"]]}
    hist_other = {"type": "bar", "title": "Distribution of cost", "x": "bin", "y": ["count"], "data": [{"bin": "a", "count": 3}, {"bin": "b", "count": 5}]}
    hist_same = {"type": "bar", "title": "Distribution of revenue", "x": "bin", "y": ["count"], "data": [{"bin": "a", "count": 4}, {"bin": "b", "count": 6}]}
    kept = _pick_charts({**REPORT, "charts": [BAR, dup, pie, hist_other, hist_same]})
    assert [c["title"] for c in kept] == ["SUM of revenue grouped by country", "Distribution of revenue"]
