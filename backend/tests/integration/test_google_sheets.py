"""Google Sheets connection, import and scheduled refresh, against a fake Google (httpx.MockTransport): OAuth, browsing, import, change
detection, retry/backoff, failure notification, revoked grants, multi-user isolation, scheduler claim."""
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, unquote, urlparse

import httpx
import pytest

from backend.app.db.session import SessionLocal
from backend.app.integrations import google
from backend.app.models import Connection, DatasetSource, RefreshRun
from backend.app.services import refresh, scheduler
from backend.tests.conftest import _auth

API = "/api/v1/integrations"
SID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"


class FakeGoogle:
    def __init__(self):
        self.sheets = {"Sales": [["Region", "Revenue", "Day"], ["North", 100, "2024-01-01"], ["South", 250.5, "2024-01-02"], ["East", 80, "2024-01-03"]],
                       "Other": [["a", "b"], [1, 2]]}
        self.token_error = None      # e.g. "invalid_grant"
        self.sheets_status = 200
        self.calls = []
        self.token_calls = 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        u = req.url
        self.calls.append(str(u))
        if u.host == "oauth2.googleapis.com" and u.path == "/token":
            self.token_calls += 1
            if self.token_error:
                return httpx.Response(400, json={"error": self.token_error})
            form = parse_qs(req.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                return httpx.Response(200, json={"access_token": "AT1", "refresh_token": "RT1", "expires_in": 3600, "scope": "x"})
            return httpx.Response(200, json={"access_token": f"AT{self.token_calls}", "expires_in": 3600})
        if u.host == "openidconnect.googleapis.com":
            return httpx.Response(200, json={"email": "Owner@Gmail.com"})
        if u.host == "oauth2.googleapis.com" and u.path == "/revoke":
            return httpx.Response(200)
        if req.headers.get("authorization") is None:
            return httpx.Response(401)
        if self.sheets_status != 200 and "sheets.googleapis.com" in u.host:
            return httpx.Response(self.sheets_status, json={})
        if u.host == "www.googleapis.com":
            return httpx.Response(200, json={"files": [{"id": SID, "name": "Q1 Sales", "modifiedTime": "2024-02-01T00:00:00Z", "owners": [{"displayName": "Owner"}]}]})
        if u.path == f"/v4/spreadsheets/{SID}":
            return httpx.Response(200, json={"properties": {"title": "Q1 Sales"}, "sheets": [
                {"properties": {"sheetId": 1, "title": "Sales", "gridProperties": {"rowCount": 100, "columnCount": 3}}},
                {"properties": {"sheetId": 2, "title": "Other", "gridProperties": {"rowCount": 10, "columnCount": 2}}},
                {"properties": {"sheetId": 3, "title": "Hidden", "hidden": True}}]})
        m = re.match(rf"/v4/spreadsheets/{SID}/values/(.+)$", u.raw_path.decode().split("?")[0])
        if m:
            title = unquote(m.group(1)).strip("'")
            return httpx.Response(200, json={"values": self.sheets[title]}) if title in self.sheets else httpx.Response(404, json={})
        return httpx.Response(404)


@pytest.fixture()
def fake(monkeypatch):
    f = FakeGoogle()
    monkeypatch.setattr(google, "_client", lambda: httpx.Client(transport=httpx.MockTransport(f.handler)))
    mails = []
    monkeypatch.setattr("backend.app.services.mailer.send_mail", lambda to, subject, body, attachments=None: mails.append((to, subject, body)) or (True, ""))
    f.mails = mails
    return f


@pytest.fixture(scope="module")
def auth(client):
    return _auth(client, "gs-owner@test.io")


@pytest.fixture(scope="module")
def other_auth(client):
    return _auth(client, "gs-intruder@test.io")


def connect(client, auth, fake):
    r = client.get(f"{API}/google/connect", headers=auth)
    assert r.status_code == 200, r.text
    q = parse_qs(urlparse(r.json()["url"]).query)
    assert q["access_type"] == ["offline"] and "spreadsheets.readonly" in q["scope"][0]
    assert not any("auth/spreadsheets " in s or s.endswith("auth/spreadsheets") for s in q["scope"][0].split())   # read-only scopes only
    cb = client.get(f"{API}/google/callback", params={"code": "good", "state": q["state"][0]}, follow_redirects=False)
    assert cb.status_code == 303 and cb.headers["location"].endswith("/datasets?google=connected")
    return client.get(f"{API}/google/status", headers=auth).json()["connections"][0]


def do_import(client, auth, conn, **kw):
    body = {"connection_id": conn["id"], "spreadsheet_id": SID, "spreadsheet_name": "Q1 Sales", "worksheets": ["Sales"], "interval": "1h", **kw}
    r = client.post(f"{API}/google/import", headers=auth, json=body)
    assert r.status_code == 201, r.text
    return r.json()["datasets"][0]


def test_oauth_state_and_connect(client, auth, fake):
    assert client.get(f"{API}/google/status").status_code == 401
    conn = connect(client, auth, fake)
    assert conn["email"] == "owner@gmail.com" and conn["status"] == "active"
    assert "token" not in str(conn).lower()
    # forged / replayed-with-wrong-signature state never creates a connection
    bad = client.get(f"{API}/google/callback", params={"code": "good", "state": "garbage"}, follow_redirects=False)
    assert bad.headers["location"].endswith("google=invalid_state")
    denied = client.get(f"{API}/google/callback", params={"error": "access_denied", "state": google.make_state(1)}, follow_redirects=False)
    assert denied.headers["location"].endswith("google=denied")
    # tokens are encrypted at rest
    with SessionLocal() as db:
        c = db.get(Connection, conn["id"])
        assert "AT1" not in c.access_token_enc and "RT1" not in c.refresh_token_enc


def test_browse_and_import(client, auth, fake):
    conn = connect(client, auth, fake)
    sheets = client.get(f"{API}/google/connections/{conn['id']}/spreadsheets", headers=auth).json()
    assert sheets["files"][0]["name"] == "Q1 Sales"
    ws = client.get(f"{API}/google/connections/{conn['id']}/spreadsheets/{SID}/worksheets", headers=auth).json()
    assert [w["title"] for w in ws["worksheets"]] == ["Sales", "Other"]   # hidden sheet not offered
    assert client.get(f"{API}/google/connections/{conn['id']}/spreadsheets/bad!id/worksheets", headers=auth).status_code == 422
    ds = do_import(client, auth, conn)
    assert ds["row_count"] == 3 and ds["source_type"] == "google_sheets"
    prev = client.get(f"/api/v1/datasets/{ds['id']}/preview", headers=auth).json()
    assert {c["name"] for c in prev["columns"]} == {"Region", "Revenue", "Day"}
    src = client.get(f"{API}/sources/{ds['id']}", headers=auth).json()
    assert src["interval"] == "1h" and src["next_run_at"] and src["spreadsheet_id"] == SID
    hist = client.get(f"{API}/sources/{ds['id']}/history", headers=auth).json()["runs"]
    assert hist[0]["trigger"] == "import" and hist[0]["status"] == "success"
    # several worksheets at once
    many = client.post(f"{API}/google/import", headers=auth, json={"connection_id": conn["id"], "spreadsheet_id": SID, "spreadsheet_name": "Q1", "worksheets": ["Sales", "Other"]})
    assert many.status_code == 201 and len(many.json()["datasets"]) == 2


def test_manual_refresh_detects_change_and_unchanged(client, auth, fake):
    ds = do_import(client, auth, connect(client, auth, fake))
    same = client.post(f"{API}/sources/{ds['id']}/refresh", headers=auth).json()
    assert same["run"]["status"] == "unchanged"
    fake.sheets["Sales"].append(["West", 400, "2024-01-04"])
    r = client.post(f"{API}/sources/{ds['id']}/refresh", headers=auth).json()
    assert r["run"]["status"] == "success" and r["run"]["rows"] == 4 and r["run"]["rows_before"] == 3
    assert client.get(f"/api/v1/datasets/{ds['id']}", headers=auth).json()["row_count"] == 4


def test_isolation(client, auth, other_auth, fake):
    conn = connect(client, auth, fake)
    ds = do_import(client, auth, conn)
    for method, url, kw in [("get", f"{API}/sources/{ds['id']}", {}), ("put", f"{API}/sources/{ds['id']}", {"json": {"interval": "1d"}}),
                            ("post", f"{API}/sources/{ds['id']}/refresh", {}), ("get", f"{API}/sources/{ds['id']}/history", {}),
                            ("get", f"{API}/google/connections/{conn['id']}/spreadsheets", {}), ("delete", f"{API}/google/connections/{conn['id']}", {})]:
        assert getattr(client, method)(url, headers=other_auth, **kw).status_code == 404, url
    # cannot import using someone else's connection
    r = client.post(f"{API}/google/import", headers=other_auth, json={"connection_id": conn["id"], "spreadsheet_id": SID, "worksheets": ["Sales"]})
    assert r.status_code == 404
    assert client.get(f"{API}/google/status", headers=other_auth).json()["connections"] == []


def test_schedule_configuration_validation(client, auth, fake):
    ds = do_import(client, auth, connect(client, auth, fake), interval="off")
    assert client.get(f"{API}/sources/{ds['id']}", headers=auth).json()["next_run_at"] is None
    assert client.put(f"{API}/sources/{ds['id']}", headers=auth, json={"interval": "every-second"}).status_code == 422
    for iv in ("15m", "1h", "1d", "1w", "1M"):
        s = client.put(f"{API}/sources/{ds['id']}", headers=auth, json={"interval": iv}).json()
        assert s["interval"] == iv and s["next_run_at"]


def test_next_after_intervals():
    base = datetime(2024, 1, 31, 10, 0, tzinfo=UTC)
    assert refresh.next_after(base, "15m") == base + timedelta(minutes=15)
    assert refresh.next_after(base, "1M") == datetime(2024, 2, 29, 10, 0, tzinfo=UTC)
    assert refresh.next_after(datetime(2024, 12, 15, tzinfo=UTC), "1M") == datetime(2025, 1, 15, tzinfo=UTC)
    assert refresh.next_after(base, "off") is None


def _force_due(dataset_id):
    with SessionLocal() as db:
        s = db.get(DatasetSource, dataset_id)
        s.next_run_at = datetime.now(UTC) - timedelta(seconds=5)
        s.running_since = None
        db.commit()


def test_scheduler_runs_due_job_with_retry_then_notifies(client, auth, fake):
    ds = do_import(client, auth, connect(client, auth, fake), interval="15m")
    fake.sheets["Sales"].append(["West", 1, "2024-01-09"])
    _force_due(ds["id"])
    assert scheduler.tick()["refreshed"] >= 1
    assert client.get(f"/api/v1/datasets/{ds['id']}", headers=auth).json()["row_count"] == 4
    # Google starts failing: retries at 2m, 10m, 30m, then fails and notifies once
    fake.sheets_status = 500
    statuses = []
    for _ in range(4):
        _force_due(ds["id"])
        scheduler.tick()
        statuses.append(client.get(f"{API}/sources/{ds['id']}", headers=auth).json())
    assert [s["last_status"] for s in statuses] == ["retrying", "retrying", "retrying", "failed"]
    nxt = datetime.fromisoformat(statuses[0]["next_run_at"])
    assert timedelta(minutes=1) < nxt - datetime.now(UTC) <= timedelta(minutes=2, seconds=5)
    notes = client.get(f"{API}/notifications", headers=auth).json()
    mine = [n for n in notes["items"] if n["kind"] == "refresh_failed" and str(ds["id"]) in n["link"]]
    assert len(mine) == 1 and notes["unread"] >= 1
    assert any("Refresh failed" in m[1] and m[0] == "gs-owner@test.io" for m in fake.mails)
    runs = client.get(f"{API}/sources/{ds['id']}/history", headers=auth).json()["runs"]
    assert [r["status"] for r in runs[:4]] == ["failed"] * 4 and runs[0]["attempt"] == 4
    # recovery clears the failure state and keeps the schedule
    fake.sheets_status = 200
    _force_due(ds["id"])
    scheduler.tick()
    s = client.get(f"{API}/sources/{ds['id']}", headers=auth).json()
    assert s["last_status"] in ("success", "unchanged") and s["consecutive_failures"] == 0 and s["next_run_at"]


def test_notifications_read_and_isolation(client, auth, other_auth, fake):
    items = client.get(f"{API}/notifications", headers=auth).json()["items"]
    assert items
    assert client.post(f"{API}/notifications/{items[0]['id']}/read", headers=other_auth).status_code == 404
    assert client.get(f"{API}/notifications", headers=other_auth).json()["items"] == []
    assert client.post(f"{API}/notifications/{items[0]['id']}/read", headers=auth).status_code == 204
    assert client.post(f"{API}/notifications/read-all", headers=auth).status_code == 204
    assert client.get(f"{API}/notifications", headers=auth).json()["unread"] == 0


def test_revoked_grant_stops_schedule_and_reconnect_revives(client, auth, fake):
    conn = connect(client, auth, fake)
    ds = do_import(client, auth, conn, interval="1h")
    with SessionLocal() as db:   # force the access token to be expired so a refresh is needed
        c = db.get(Connection, conn["id"])
        c.expires_at = datetime.now(UTC) - timedelta(hours=1)
        db.commit()
    fake.token_error = "invalid_grant"
    _force_due(ds["id"])
    scheduler.tick()
    s = client.get(f"{API}/sources/{ds['id']}", headers=auth).json()
    assert s["last_status"] == "failed" and "connect" in s["last_error"].lower() and s["next_run_at"] is None
    assert client.get(f"{API}/google/status", headers=auth).json()["connections"][0]["status"] == "revoked"
    fake.token_error = None
    connect(client, auth, fake)   # reconnect
    s = client.get(f"{API}/sources/{ds['id']}", headers=auth).json()
    assert s["next_run_at"] is not None


def test_claim_is_exclusive(client, auth, fake):
    ds = do_import(client, auth, connect(client, auth, fake), interval="15m")
    _force_due(ds["id"])
    with SessionLocal() as a, SessionLocal() as b:
        first, second = refresh.claim_due(a, 50), refresh.claim_due(b, 50)
    assert ds["id"] in first and ds["id"] not in second


def test_disconnect_keeps_data_and_stops_refresh(client, auth, fake):
    conn = connect(client, auth, fake)
    ds = do_import(client, auth, conn)
    assert client.delete(f"{API}/google/connections/{conn['id']}", headers=auth).status_code == 204
    assert any("oauth2.googleapis.com/revoke" in c for c in fake.calls)
    assert client.get(f"/api/v1/datasets/{ds['id']}", headers=auth).json()["row_count"] == 3
    s = client.get(f"{API}/sources/{ds['id']}", headers=auth).json()
    assert s["interval"] == "off" and s["connection_id"] is None


def test_dataset_delete_removes_source_and_history(client, auth, fake):
    ds = do_import(client, auth, connect(client, auth, fake))
    assert client.delete(f"/api/v1/datasets/{ds['id']}", headers=auth).status_code in (200, 204)
    with SessionLocal() as db:
        assert db.get(DatasetSource, ds["id"]) is None
        assert db.query(RefreshRun).filter(RefreshRun.dataset_id == ds["id"]).count() == 0


def test_values_to_frame_edge_cases():
    df, notes = google.values_to_frame([["A", "A", ""], [1, 2, 3], [4], [], ["", "", ""]])
    assert list(df.columns) == ["A", "A_2", "column_3"] and len(df) == 2 and notes
    with pytest.raises(Exception, match="no data rows"):
        google.values_to_frame([["only header"]])


def test_not_configured(client, auth, monkeypatch):
    monkeypatch.setattr(google.settings, "google_client_id", "")
    assert client.get(f"{API}/google/status", headers=auth).json()["configured"] is False
    assert client.get(f"{API}/google/connect", headers=auth).status_code == 503
