"""Dashboards end to end: CRUD, widgets, layout, data with filters/drill, PDF export, plan of isolation."""
import pytest

from backend.tests.conftest import _auth

API = "/api/v1/dashboards"


@pytest.fixture(scope="module")
def auth(client):
    return _auth(client, "dash-owner@test.io")


@pytest.fixture(scope="module")
def other_auth(client):
    return _auth(client, "dash-intruder@test.io")


@pytest.fixture(scope="module")
def ds(client, auth, sales_df):
    r = client.post("/api/v1/datasets", headers=auth, files={"file": ("dash_sales.csv", sales_df.to_csv(index=False).encode(), "text/csv")})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture(scope="module")
def dash(client, auth, ds):
    d = client.post(API, headers=auth, json={"name": "Sales board", "description": "demo"}).json()
    base = {"dataset_id": ds["id"]}
    ws = [
        {**base, "type": "kpi", "title": "Revenue", "config": {"metric": {"agg": "sum", "column": "revenue"}}, "w": 3, "h": 2},
        {**base, "type": "bar", "title": "By region", "config": {"metric": {"agg": "sum", "column": "revenue"}, "dimension": "region", "drill": ["region", "category"]}, "w": 6},
        {**base, "type": "line", "title": "Trend", "config": {"metric": {"agg": "sum", "column": "revenue"}, "dimension": "order_date", "grain": "month"}, "w": 6},
        {**base, "type": "pie", "title": "Mix", "config": {"metric": {"agg": "count"}, "dimension": "category"}},
        {**base, "type": "table", "title": "Rows", "config": {"columns": ["order_id", "region", "revenue"], "sort_by": "revenue"}, "w": 12},
    ]
    for w in ws:
        r = client.post(f"{API}/{d['id']}/widgets", headers=auth, json=w)
        assert r.status_code == 201, r.text
    return client.get(f"{API}/{d['id']}", headers=auth).json()


def test_crud_and_listing(client, auth):
    d = client.post(API, headers=auth, json={"name": "  Temp  "}).json()
    assert d["name"] == "Temp"
    assert client.patch(f"{API}/{d['id']}", headers=auth, json={"name": "Renamed"}).json()["name"] == "Renamed"
    assert any(x["id"] == d["id"] for x in client.get(API, headers=auth).json())
    assert client.delete(f"{API}/{d['id']}", headers=auth).status_code == 204
    assert client.get(f"{API}/{d['id']}", headers=auth).status_code == 404
    assert client.post(API, headers=auth, json={"name": ""}).status_code == 422
    assert client.get(API).status_code == 401


def test_widgets_listed_in_layout_order(dash):
    assert len(dash["widgets"]) == 5
    boxes = [(w["y"], w["x"]) for w in dash["widgets"]]
    assert boxes == sorted(boxes)
    assert all(0 <= w["x"] and w["x"] + w["w"] <= 12 for w in dash["widgets"])


def test_new_widgets_fill_free_space(client, auth, ds):
    d = client.post(API, headers=auth, json={"name": "packing"}).json()
    k = {"dataset_id": ds["id"], "type": "kpi", "config": {"metric": {"agg": "count"}}, "w": 3, "h": 2}
    boxes = [client.post(f"{API}/{d['id']}/widgets", headers=auth, json=k).json() for _ in range(5)]
    assert [(b["x"], b["y"]) for b in boxes] == [(0, 0), (3, 0), (6, 0), (9, 0), (0, 2)]   # a row fills left to right, then wraps


def test_data_matches_dataframe(client, auth, dash, sales_df):
    r = client.post(f"{API}/{dash['id']}/data", headers=auth, json={}).json()["widgets"]
    by_title = {w["title"]: r[str(w["id"])] for w in dash["widgets"]}
    assert by_title["Revenue"]["value"] == pytest.approx(sales_df["revenue"].sum())
    bar = {d["x"]: d["Sum of revenue"] for d in by_title["By region"]["spec"]["data"]}
    for k, v in sales_df.groupby("region")["revenue"].sum().items():
        assert bar[k] == pytest.approx(v)
    assert by_title["By region"]["drill"]["can_drill"] is True
    assert by_title["Rows"]["total"] == len(sales_df)


def test_global_filter_and_cross_filter_and_drill(client, auth, dash, sales_df):
    wid = {w["title"]: str(w["id"]) for w in dash["widgets"]}
    f = [{"column": "region", "op": "eq", "value": "North"}]
    r = client.post(f"{API}/{dash['id']}/data", headers=auth, json={"filters": f}).json()["widgets"]
    assert r[wid["Revenue"]]["value"] == pytest.approx(sales_df[sales_df.region == "North"]["revenue"].sum())
    assert {d["x"] for d in r[wid["By region"]]["spec"]["data"]} == {"North"}
    # drill North -> categories
    r = client.post(f"{API}/{dash['id']}/data", headers=auth, json={"drill": {wid["By region"]: ["North"]}, "widgets": [int(wid["By region"])]}).json()["widgets"]
    d = r[wid["By region"]]
    assert d["drill"]["dimension"] == "category" and {x["x"] for x in d["spec"]["data"]} <= {"A", "B"}
    assert list(r) == [wid["By region"]]   # only the requested widget was computed
    # bad operator -> that widget reports an error, request still succeeds
    r = client.post(f"{API}/{dash['id']}/data", headers=auth, json={"filters": [{"column": "region", "op": "bogus", "value": 1}]}).json()["widgets"]
    assert all(v["kind"] == "error" for v in r.values())


def test_cross_filter_skips_source_widget(client, auth, dash):
    wid = {w["title"]: w["id"] for w in dash["widgets"]}
    f = [{"column": "region", "op": "eq", "value": "North", "source": wid["By region"]}]
    r = client.post(f"{API}/{dash['id']}/data", headers=auth, json={"filters": f}).json()["widgets"]
    assert len(r[str(wid["By region"])]["spec"]["data"]) == 3          # the clicked chart still shows every region
    assert r[str(wid["Rows"])]["total"] < 300                           # everything else is filtered


def test_layout_save_validates_and_persists(client, auth, dash):
    items = [{"id": w["id"], "x": 0, "y": i * 3, "w": 99, "h": 1} for i, w in enumerate(dash["widgets"])]
    out = client.put(f"{API}/{dash['id']}/layout", headers=auth, json=items).json()
    assert all(w["w"] == 12 and w["x"] == 0 and w["h"] == 2 for w in out["widgets"])   # clamped to the grid
    assert client.put(f"{API}/{dash['id']}/layout", headers=auth, json=[{"id": 999999, "x": 0, "y": 0, "w": 3, "h": 3}]).status_code == 404


def test_widget_validation(client, auth, dash, ds):
    bad = {"dataset_id": ds["id"], "type": "bar", "config": {"metric": {"agg": "sum", "column": "region"}, "dimension": "region"}}
    assert client.post(f"{API}/{dash['id']}/widgets", headers=auth, json=bad).status_code == 422
    assert client.post(f"{API}/{dash['id']}/widgets", headers=auth, json={**bad, "type": "radar"}).status_code == 422


def test_filter_controls_and_options(client, auth, dash, ds):
    r = client.patch(f"{API}/{dash['id']}", headers=auth, json={"filters": [{"column": "region", "label": "Region", "dataset_id": ds["id"]}]})
    assert r.json()["filters"][0]["column"] == "region"
    o = client.get(f"{API}/{dash['id']}/filter-options", headers=auth, params={"dataset_id": ds["id"], "column": "region"}).json()
    assert set(o["values"]) == {"North", "South", "East"}
    assert client.get(f"{API}/{dash['id']}/filter-options", headers=auth, params={"dataset_id": ds["id"], "column": "ghost"}).status_code == 422


def test_pdf_export(client, auth, dash):
    r = client.post(f"{API}/{dash['id']}/export.pdf", headers=auth, json={"filters": [{"column": "region", "op": "eq", "value": "North"}]})
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF") and len(r.content) > 3000
    assert "Sales%20board.pdf" in r.headers["content-disposition"]


def test_isolation(client, auth, other_auth, dash, ds):
    wid = dash["widgets"][0]["id"]
    for method, url, kw in [("get", f"{API}/{dash['id']}", {}), ("patch", f"{API}/{dash['id']}", {"json": {"name": "x"}}), ("delete", f"{API}/{dash['id']}", {}),
                            ("post", f"{API}/{dash['id']}/data", {"json": {}}), ("post", f"{API}/{dash['id']}/export.pdf", {"json": {}}),
                            ("put", f"{API}/{dash['id']}/layout", {"json": []}), ("delete", f"{API}/{dash['id']}/widgets/{wid}", {})]:
        assert getattr(client, method)(url, headers=other_auth, **kw).status_code == 404, url
    assert client.get(API, headers=other_auth).json() == []
    mine = client.post(API, headers=other_auth, json={"name": "theirs"}).json()
    # cannot build a widget on someone else's dataset
    r = client.post(f"{API}/{mine['id']}/widgets", headers=other_auth, json={"dataset_id": ds["id"], "type": "kpi", "config": {"metric": {"agg": "count"}}})
    assert r.status_code == 404
    # cannot move a widget id from another dashboard through own dashboard
    assert client.put(f"{API}/{mine['id']}/layout", headers=other_auth, json=[{"id": wid, "x": 0, "y": 0, "w": 3, "h": 3}]).status_code == 404


def test_widget_survives_dataset_delete(client, auth, dash, ds):
    d = client.post(API, headers=auth, json={"name": "temp-del"}).json()
    up = client.post("/api/v1/datasets", headers=auth, files={"file": ("tmp_del.csv", b"a,b\n1,2\n3,4\n", "text/csv")}).json()
    client.post(f"{API}/{d['id']}/widgets", headers=auth, json={"dataset_id": up["id"], "type": "kpi", "config": {"metric": {"agg": "sum", "column": "a"}}})
    client.delete(f"/api/v1/datasets/{up['id']}", headers=auth)
    w = client.post(f"{API}/{d['id']}/data", headers=auth, json={}).json()["widgets"]
    assert list(w.values())[0]["kind"] == "error"
