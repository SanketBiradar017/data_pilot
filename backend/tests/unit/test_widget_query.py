import pandas as pd
import pytest

from backend.app.analytics import widget_query as wq
from backend.app.core.exceptions import AppError


@pytest.fixture()
def df():
    return pd.DataFrame({
        "region": ["N", "N", "S", "S", "E", "E", "E"], "city": ["a", "b", "c", "c", "d", "d", "e"],
        "revenue": [10.0, 20.0, 30.0, 40.0, 5.0, 5.0, None], "units": [1, 2, 3, 4, 5, 6, 7],
        "day": pd.to_datetime(["2024-01-05", "2024-01-20", "2024-02-03", "2024-02-04", "2024-03-01", "2024-03-02", "2024-03-03"])})


def cfg(wtype, df, **c):
    return wq.validate_config(wtype, c, df)


def test_kpi_and_aggs(df):
    run = lambda agg, col=None: wq.run_widget(df, "kpi", cfg("kpi", df, metric={"agg": agg, "column": col}))["value"]  # noqa: E731
    assert run("sum", "revenue") == 110 and run("avg", "revenue") == pytest.approx(110 / 6) and run("count") == 7
    assert run("count", "revenue") == 6 and run("nunique", "region") == 3 and run("max", "units") == 7 and run("min", "units") == 1


def test_bar_group_sort_limit(df):
    r = wq.run_widget(df, "bar", cfg("bar", df, metric={"agg": "sum", "column": "revenue"}, dimension="region", limit=2))
    assert [d["x"] for d in r["spec"]["data"]] == ["S", "N"] and r["truncated"] is True
    assert r["spec"]["data"][0]["Sum of revenue"] == 70


def test_line_time_grain(df):
    r = wq.run_widget(df, "line", cfg("line", df, metric={"agg": "sum", "column": "units"}, dimension="day", grain="month"))
    assert [(d["x"], d["Sum of units"]) for d in r["spec"]["data"]] == [("2024-01", 3), ("2024-02", 7), ("2024-03", 18)]


def test_filters_all_ops(df):
    def n(*f):
        return wq.run_widget(df, "kpi", cfg("kpi", df, metric={"agg": "count"}), filters=list(f))["value"]
    assert n({"column": "region", "op": "eq", "value": "N"}) == 2
    assert n({"column": "region", "op": "ne", "value": "N"}) == 5
    assert n({"column": "region", "op": "in", "value": ["N", "S"]}) == 4
    assert n({"column": "units", "op": "gte", "value": 5}) == 3
    assert n({"column": "units", "op": "lte", "value": "2"}) == 2
    assert n({"column": "units", "op": "between", "value": [2, 4]}) == 3
    assert n({"column": "day", "op": "gte", "value": "2024-02-01"}) == 5
    assert n({"column": "city", "op": "contains", "value": "C"}) == 2
    assert n({"column": "nope", "op": "eq", "value": 1}) == 7          # other dataset's column: ignored
    assert n({"column": "region", "op": "eq", "value": "N"}, {"column": "units", "op": "gte", "value": 2}) == 1   # AND


def test_drill_down_path(df):
    c = cfg("bar", df, metric={"agg": "sum", "column": "units"}, dimension="region", drill=["region", "city"])
    top = wq.run_widget(df, "bar", c)
    assert top["drill"]["can_drill"] and top["drill"]["dimension"] == "region"
    sub = wq.run_widget(df, "bar", c, drill=["S"])
    assert sub["drill"]["dimension"] == "city" and sub["drill"]["can_drill"] is False
    assert [d["x"] for d in sub["spec"]["data"]] == ["c"] and sub["spec"]["data"][0]["Sum of units"] == 7
    assert wq.run_widget(df, "bar", c, drill=["S", "c", "extra"])["drill"]["level"] == 1   # cannot drill past the path


def test_table(df):
    r = wq.run_widget(df, "table", cfg("table", df, columns=["region", "units"], sort_by="units"), filters=[{"column": "region", "op": "eq", "value": "E"}])
    assert r["total"] == 3 and r["rows"][0]["units"] == 7 and r["columns"] == ["region", "units"]


@pytest.mark.parametrize("wtype,c", [
    ("kpi", {"metric": {"agg": "sum", "column": "region"}}),          # not numeric
    ("kpi", {"metric": {"agg": "median", "column": "units"}}),         # unknown agg
    ("kpi", {"metric": {"agg": "sum", "column": "ghost"}}),
    ("bar", {"metric": {"agg": "count"}, "dimension": "ghost"}),
    ("line", {"metric": {"agg": "count"}, "dimension": "day", "grain": "decade"}),
    ("scatter", {}),
    ("table", {"columns": ["ghost"]}),
])
def test_invalid_configs_rejected(df, wtype, c):
    with pytest.raises(AppError):
        wq.validate_config(wtype, c, df)


def test_bad_filters_rejected(df):
    k = cfg("kpi", df, metric={"agg": "count"})
    for bad in ({"column": "region", "op": "; DROP TABLE x", "value": 1}, {"column": "units", "op": "gte", "value": "abc"},
                {"column": "units", "op": "between", "value": [1]}, {"column": "day", "op": "gte", "value": "not a date"}):
        with pytest.raises(AppError):
            wq.run_widget(df, "kpi", k, filters=[bad])


def test_distinct_values(df):
    assert wq.distinct_values(df, "region")["values"] == ["E", "N", "S"] or set(wq.distinct_values(df, "region")["values"]) == {"N", "S", "E"}
    assert wq.distinct_values(df, "units") == {"kind": "range", "min": 1, "max": 7}
    assert wq.distinct_values(df, "day")["kind"] == "date"
