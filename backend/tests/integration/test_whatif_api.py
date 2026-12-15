"""What-if simulation API: baseline, scenarios, insights, saved simulations, validation and per-user isolation."""
import numpy as np
import pandas as pd
import pytest

API = "/api/v1/whatif"


def make() -> pd.DataFrame:
    rng = np.random.default_rng(3)
    d = pd.DataFrame({"order_date": pd.date_range("2024-01-01", periods=240, freq="2D")})
    d["units"] = rng.integers(5, 15, len(d))
    d["revenue"] = d["units"] * 25.0
    d["cost"] = d["revenue"] * 0.62
    d["region"] = rng.choice(["N", "S"], len(d))
    return d


@pytest.fixture(scope="module")
def df():
    return make()


@pytest.fixture(scope="module")
def ds(client, auth, df):
    r = client.post("/api/v1/datasets", headers=auth, files={"file": ("shop.csv", df.to_csv(index=False).encode(), "text/csv")})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture(scope="module")
def notext_ds(client, auth):
    r = client.post("/api/v1/datasets", headers=auth, files={"file": ("notes.txt", b"just some prose about nothing numeric.", "text/plain")})
    assert r.status_code == 201, r.text
    return r.json()


SCN = [{"name": "Worst", "kind": "worst", "assumptions": {"price_pct": -5, "volume_pct": -10, "cost_pct": 8}},
       {"name": "Expected", "kind": "expected", "assumptions": {"price_pct": 3, "elasticity": -1}},
       {"name": "Best", "kind": "best", "assumptions": {"price_pct": 6, "volume_pct": 10, "cost_pct": -3}}]


def test_baseline_matches_dataset_totals(client, auth, ds, df):
    r = client.get(f"{API}/baseline/{ds['id']}", headers=auth)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["columns"]["revenue"] == "revenue" and j["columns"]["cost"] == "cost" and j["columns"]["quantity"] == "units"
    assert j["actual"]["revenue"] == pytest.approx(df.revenue.sum()) and j["actual"]["profit"] == pytest.approx(df.revenue.sum() - df.cost.sum())
    assert j["actual"]["margin"] == pytest.approx(38.0, abs=0.01)
    assert len(j["series"]) == 16 and j["suggest"]["derived_from_history"] and "revenue" in j["options"]["numeric"]
    last3 = client.get(f"{API}/baseline/{ds['id']}?window=last_3", headers=auth).json()
    assert last3["scope"] == "last 3 months" and last3["actual"]["revenue"] < j["actual"]["revenue"]


def test_baseline_errors(client, auth, ds, notext_ds):
    assert client.get(f"{API}/baseline/{ds['id']}?revenue=region", headers=auth).status_code == 400
    assert client.get(f"{API}/baseline/{ds['id']}?window=decade", headers=auth).status_code == 400
    assert client.get(f"{API}/baseline/99999", headers=auth).status_code == 404
    assert client.get(f"{API}/baseline/{notext_ds['id']}", headers=auth).status_code == 400   # not a table


def test_simulate_returns_ordered_scenarios_and_insights(client, auth, ds):
    r = client.post(f"{API}/simulate", headers=auth, json={"dataset_id": ds["id"], "scenarios": SCN})
    assert r.status_code == 200, r.text
    j = r.json()
    prof = {s["kind"]: s["projected"]["profit"] for s in j["scenarios"]}
    assert prof["worst"] < prof["expected"] < prof["best"]
    assert j["kind"] == "whatif_estimate" and "ESTIMATES" in j["disclaimer"] and j["narrative"] is None
    assert {i["kind"] for i in j["insights"]} >= {"finding", "range", "recommendation"}
    assert all(len(s["monthly"]) == 16 and s["sensitivity"] for s in j["scenarios"])


def test_simulate_narrative_is_rule_based_without_llm(client, auth, ds):
    j = client.post(f"{API}/simulate", headers=auth, json={"dataset_id": ds["id"], "scenarios": SCN, "narrative": True}).json()
    assert j["narrative"] and j["ai_enhanced"] is False


@pytest.mark.parametrize("patch,code", [
    ({"scenarios": []}, 422),
    ({"scenarios": [{"name": "A", "assumptions": {"price_pct": 9999}}]}, 400),
    ({"scenarios": [{"name": "A", "assumptions": {"nonsense": 1}}]}, 400),
    ({"scenarios": [{"name": "A"}, {"name": "a"}]}, 400),
    ({"scenarios": [{"name": "A", "kind": "weird"}]}, 422),
    ({"window": "decade"}, 422),
    ({"cost": "nope"}, 400),
    ({"revenue": "region"}, 400),
    ({"number_mode": "euro"}, 422),
])
def test_simulate_validation(client, auth, ds, patch, code):
    body = {"dataset_id": ds["id"], "scenarios": SCN, **patch}
    assert client.post(f"{API}/simulate", headers=auth, json=body).status_code == code


def test_requires_login_and_hides_other_users_datasets(client, ds, other_auth):
    assert client.get(f"{API}/baseline/{ds['id']}").status_code in (401, 403)
    assert client.get(f"{API}/baseline/{ds['id']}", headers=other_auth).status_code == 404
    assert client.post(f"{API}/simulate", headers=other_auth, json={"dataset_id": ds["id"], "scenarios": SCN}).status_code == 404


def test_saved_simulations_crud_and_isolation(client, auth, other_auth, ds):
    body = {"dataset_id": ds["id"], "name": "Q3 plan", "window": "last_6", "scenarios": SCN}
    r = client.post(f"{API}/saved", headers=auth, json=body)
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["config"]["scenarios"][1]["assumptions"]["elasticity"] == -1 and r.json()["config"]["window"] == "last_6"
    assert [x["id"] for x in client.get(f"{API}/saved?dataset_id={ds['id']}", headers=auth).json()] == [sid]
    assert client.get(f"{API}/saved", headers=other_auth).json() == []
    assert client.put(f"{API}/saved/{sid}", headers=other_auth, json=body).status_code == 404
    assert client.delete(f"{API}/saved/{sid}", headers=other_auth).status_code == 404
    up = client.put(f"{API}/saved/{sid}", headers=auth, json={**body, "name": "Q3 plan v2"})
    assert up.status_code == 200 and up.json()["name"] == "Q3 plan v2"
    assert client.delete(f"{API}/saved/{sid}", headers=auth).status_code == 204
    assert client.get(f"{API}/saved", headers=auth).json() == []


def test_saving_validates_and_cannot_target_foreign_dataset(client, auth, other_auth, ds):
    bad = {"dataset_id": ds["id"], "name": "x", "scenarios": [{"name": "A", "assumptions": {"volume_pct": 1000}}]}
    assert client.post(f"{API}/saved", headers=auth, json=bad).status_code == 400
    assert client.post(f"{API}/saved", headers=other_auth, json={"dataset_id": ds["id"], "name": "steal", "scenarios": SCN}).status_code == 404
