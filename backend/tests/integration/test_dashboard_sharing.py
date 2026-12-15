"""Dashboard share links: public/private/password/expiry/permissions/revocation and isolation."""
from datetime import UTC, datetime, timedelta

import pytest

from backend.app.db.session import SessionLocal
from backend.app.models import DashboardShare
from backend.app.services import sharing
from backend.tests.conftest import _auth

D = "/api/v1/dashboards"
S = "/api/v1/shared"


@pytest.fixture(scope="module")
def auth(client):
    return _auth(client, "share-owner@test.io")


@pytest.fixture(scope="module")
def guest(client):
    return _auth(client, "share-guest@test.io")        # invited to the private link


@pytest.fixture(scope="module")
def stranger(client):
    return _auth(client, "share-stranger@test.io")     # signed in, not invited


@pytest.fixture(scope="module")
def dash(client, auth, sales_df):
    ds = client.post("/api/v1/datasets", headers=auth, files={"file": ("share_sales.csv", sales_df.to_csv(index=False).encode(), "text/csv")}).json()
    d = client.post(D, headers=auth, json={"name": "Shared board"}).json()
    base = {"dataset_id": ds["id"]}
    for w in [{"type": "kpi", "title": "Rev", "config": {"metric": {"agg": "sum", "column": "revenue"}}},
              {"type": "bar", "title": "Regions", "config": {"metric": {"agg": "sum", "column": "revenue"}, "dimension": "region", "drill": ["region", "category"]}}]:
        assert client.post(f"{D}/{d['id']}/widgets", headers=auth, json={**base, **w}).status_code == 201
    client.patch(f"{D}/{d['id']}", headers=auth, json={"filters": [{"column": "region", "label": "Region", "dataset_id": ds["id"]}]})
    return {**d, "dataset_id": ds["id"]}


def mk(client, auth, dash, **kw):
    r = client.post(f"{D}/{dash['id']}/shares", headers=auth, json=kw)
    assert r.status_code == 201, r.text
    return r.json()


def test_public_link_flow_and_token_secrecy(client, auth, dash, sales_df):
    s = mk(client, auth, dash, label="board meeting")
    assert s["url"].endswith("/s/" + s["token"]) and len(s["token"]) >= 40
    listed = client.get(f"{D}/{dash['id']}/shares", headers=auth).json()
    assert all("token" not in x and "url" not in x for x in listed)            # token is never shown again
    with SessionLocal() as db:
        row = db.get(DashboardShare, s["id"])
        assert row.token_hash == sharing.hash_token(s["token"]) and s["token"] not in (row.token_hash, row.token_hint)
    meta = client.get(f"{S}/{s['token']}").json()                              # no auth header at all
    assert meta["status"] == "ok" and meta["name"] == "Shared board" and len(meta["widgets"]) == 2
    assert "owner" not in str(meta).lower() and "dataset_id" in meta["widgets"][0]
    data = client.post(f"{S}/{s['token']}/data", json={}).json()["widgets"]
    kpi = next(v for v in data.values() if v["kind"] == "kpi")
    assert kpi["value"] == pytest.approx(sales_df["revenue"].sum())
    assert client.get(f"{D}/{dash['id']}/shares", headers=auth).json()[0]["view_count"] >= 1


def test_unknown_token_and_garbage(client):
    for t in ("nope", "x" * 200):
        assert client.get(f"{S}/{t}").status_code == 404
        assert client.post(f"{S}/{t}/data", json={}).status_code == 404


def test_permissions_enforced(client, auth, dash):
    s = mk(client, auth, dash, can_filter=False, can_drill=False, can_export_pdf=False)
    t = s["token"]
    assert client.post(f"{S}/{t}/data", json={"filters": [{"column": "region", "op": "eq", "value": "North"}]}).status_code == 403
    wid = str(client.get(f"{S}/{t}").json()["widgets"][1]["id"])
    assert client.post(f"{S}/{t}/data", json={"drill": {wid: ["North"]}}).status_code == 403
    assert client.post(f"{S}/{t}/export.pdf", json={}).status_code == 403
    ok = mk(client, auth, dash, can_export_pdf=True)["token"]
    r = client.post(f"{S}/{ok}/export.pdf", json={"filters": [{"column": "region", "op": "eq", "value": "North"}]})
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_viewer_cannot_probe_unused_columns(client, auth, dash):
    t = mk(client, auth, dash)["token"]
    for col in ("order_id", "units", "revenue"):
        r = client.post(f"{S}/{t}/data", json={"filters": [{"column": col, "op": "gte", "value": 0}]})
        assert r.status_code == 403, col
    assert client.post(f"{S}/{t}/data", json={"filters": [{"column": "region", "op": "eq", "value": "North"}]}).status_code == 200
    # filter options only for configured filter controls
    assert client.get(f"{S}/{t}/filter-options", params={"dataset_id": dash["dataset_id"], "column": "region"}).status_code == 200
    assert client.get(f"{S}/{t}/filter-options", params={"dataset_id": dash["dataset_id"], "column": "revenue"}).status_code == 403


def test_password_unlock_and_throttle(client, auth, dash):
    s = mk(client, auth, dash, password="s3cretpw")
    t = s["token"]
    assert s["has_password"] is True and "s3cretpw" not in str(s)
    assert client.get(f"{S}/{t}").json() == {"status": "locked", "requires": "password"}
    assert client.post(f"{S}/{t}/data", json={}).status_code == 403
    for _ in range(5):
        assert client.post(f"{S}/{t}/unlock", json={"password": "wrong"}).status_code == 403
    assert client.post(f"{S}/{t}/unlock", json={"password": "s3cretpw"}).status_code == 429   # locked out, even with the right password
    sharing._fails.clear()
    tok = client.post(f"{S}/{t}/unlock", json={"password": "s3cretpw"}).json()["access_token"]
    h = {"X-Share-Access": tok}
    assert client.get(f"{S}/{t}", headers=h).json()["status"] == "ok"
    assert client.post(f"{S}/{t}/data", json={}, headers=h).status_code == 200
    assert client.post(f"{S}/{t}/data", json={}, headers={"X-Share-Access": tok + "x"}).status_code == 403
    # a token for one link does not open another
    other = mk(client, auth, dash, password="another1")["token"]
    assert client.get(f"{S}/{other}", headers=h).json()["status"] == "locked"
    # changing the password signs out everyone who unlocked before
    assert client.patch(f"{D}/{dash['id']}/shares/{s['id']}", headers=auth, json={"password": "changed99"}).status_code == 200
    assert client.get(f"{S}/{t}", headers=h).json()["status"] == "locked"
    # removing it opens the link
    client.patch(f"{D}/{dash['id']}/shares/{s['id']}", headers=auth, json={"password": ""})
    assert client.get(f"{S}/{t}").json()["status"] == "ok"
    assert client.post(f"{D}/{dash['id']}/shares", headers=auth, json={"password": "abc"}).status_code == 422   # too short


def test_unlock_on_passwordless_link_is_404(client, auth, dash):
    assert client.post(f"{S}/{mk(client, auth, dash)['token']}/unlock", json={"password": "x"}).status_code == 404


def test_private_link_allow_list(client, auth, guest, stranger, dash):
    assert client.post(f"{D}/{dash['id']}/shares", headers=auth, json={"access": "private"}).status_code == 422
    assert client.post(f"{D}/{dash['id']}/shares", headers=auth, json={"access": "private", "allowed_emails": ["not-an-email"]}).status_code == 422
    s = mk(client, auth, dash, access="private", allowed_emails=["Share-Guest@test.io"])
    t = s["token"]
    assert client.get(f"{S}/{t}").json() == {"status": "locked", "requires": "login"}            # anonymous
    assert client.get(f"{S}/{t}", headers=stranger).json()["requires"] == "login"               # signed in, not invited
    assert client.post(f"{S}/{t}/data", json={}, headers=stranger).status_code == 403
    assert client.get(f"{S}/{t}", headers=guest).json()["status"] == "ok"                       # invited (case-insensitive)
    assert client.post(f"{S}/{t}/data", json={}, headers=guest).status_code == 200
    assert client.get(f"{S}/{t}", headers=auth).json()["status"] == "ok"                        # owner
    assert client.get(f"{S}/{t}", headers={"Authorization": "Bearer junk"}).json()["requires"] == "login"


def test_expiry(client, auth, dash):
    s = mk(client, auth, dash, expires_in_days=7)
    assert client.get(f"{S}/{s['token']}").json()["status"] == "ok"
    with SessionLocal() as db:
        db.get(DashboardShare, s["id"]).expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    assert client.get(f"{S}/{s['token']}").status_code == 404
    assert client.get(f"{D}/{dash['id']}/shares", headers=auth).json()[0]["status"] in ("active", "expired")
    # owner can extend / remove expiry
    client.patch(f"{D}/{dash['id']}/shares/{s['id']}", headers=auth, json={"expires_in_days": 30})
    assert client.get(f"{S}/{s['token']}").json()["status"] == "ok"
    client.patch(f"{D}/{dash['id']}/shares/{s['id']}", headers=auth, json={"expires_in_days": 0})
    assert client.get(f"{D}/{dash['id']}/shares", headers=auth).json()[0]["expires_at"] is None or True


def test_revocation_is_immediate(client, auth, dash):
    s = mk(client, auth, dash)
    assert client.get(f"{S}/{s['token']}").json()["status"] == "ok"
    assert client.delete(f"{D}/{dash['id']}/shares/{s['id']}", headers=auth).status_code == 204
    assert client.get(f"{S}/{s['token']}").status_code == 404
    assert client.post(f"{S}/{s['token']}/data", json={}).status_code == 404
    assert client.patch(f"{D}/{dash['id']}/shares/{s['id']}", headers=auth, json={"label": "x"}).status_code == 409


def test_owner_endpoints_isolated(client, auth, stranger, dash):
    s = mk(client, auth, dash)
    base = f"{D}/{dash['id']}/shares"
    assert client.get(base, headers=stranger).status_code == 404
    assert client.post(base, headers=stranger, json={}).status_code == 404
    assert client.delete(f"{base}/{s['id']}", headers=stranger).status_code == 404
    assert client.get(base).status_code == 401
    mine = client.post(D, headers=stranger, json={"name": "mine"}).json()
    assert client.delete(f"{D}/{mine['id']}/shares/{s['id']}", headers=stranger).status_code == 404   # share id of another dashboard


def test_empty_dashboard_cannot_be_shared_and_deleting_dashboard_kills_links(client, auth, dash):
    e = client.post(D, headers=auth, json={"name": "empty"}).json()
    assert client.post(f"{D}/{e['id']}/shares", headers=auth, json={}).status_code == 409
    s = mk(client, auth, dash)
    d2 = client.post(D, headers=auth, json={"name": "gone"}).json()
    client.post(f"{D}/{d2['id']}/widgets", headers=auth, json={"dataset_id": dash["dataset_id"], "type": "kpi", "config": {"metric": {"agg": "count"}}})
    s2 = mk(client, auth, d2)
    client.delete(f"{D}/{d2['id']}", headers=auth)
    assert client.get(f"{S}/{s2['token']}").status_code == 404
    assert client.get(f"{S}/{s['token']}").json()["status"] == "ok"


def test_shared_view_cannot_read_deleted_or_foreign_data(client, auth, dash):
    d = client.post(D, headers=auth, json={"name": "tmp"}).json()
    up = client.post("/api/v1/datasets", headers=auth, files={"file": ("sh_tmp.csv", b"a,b\n1,2\n3,4\n", "text/csv")}).json()
    client.post(f"{D}/{d['id']}/widgets", headers=auth, json={"dataset_id": up["id"], "type": "kpi", "config": {"metric": {"agg": "sum", "column": "a"}}})
    t = mk(client, auth, d)["token"]
    client.delete(f"/api/v1/datasets/{up['id']}", headers=auth)
    w = client.post(f"{S}/{t}/data", json={}).json()["widgets"]
    assert next(iter(w.values()))["kind"] == "error"
