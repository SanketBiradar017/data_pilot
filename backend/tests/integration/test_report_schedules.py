"""Scheduled report emails: schedule maths, attachments, delivery results, retries, claims, isolation, SMTP attachment building."""
import io
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
from openpyxl import load_workbook

from backend.app.db.session import SessionLocal
from backend.app.models import ReportSchedule
from backend.app.services import mailer, scheduler
from backend.app.services import report_schedules as rs
from backend.tests.conftest import _auth

API = "/api/v1/report-schedules"


@pytest.fixture(scope="module")
def auth(client):
    return _auth(client, "sched-owner@test.io")


@pytest.fixture(scope="module")
def other_auth(client):
    return _auth(client, "sched-intruder@test.io")


@pytest.fixture(scope="module")
def ds(client, auth, sales_df):
    return client.post("/api/v1/datasets", headers=auth, files={"file": ("sched_sales.csv", sales_df.to_csv(index=False).encode(), "text/csv")}).json()


@pytest.fixture(scope="module")
def dash(client, auth, ds):
    d = client.post("/api/v1/dashboards", headers=auth, json={"name": "Weekly board"}).json()
    for w in [{"type": "kpi", "title": "Revenue", "config": {"metric": {"agg": "sum", "column": "revenue"}}},
              {"type": "bar", "title": "By region", "config": {"metric": {"agg": "sum", "column": "revenue"}, "dimension": "region"}},
              {"type": "table", "title": "Rows", "config": {"columns": ["order_id", "region"]}}]:
        client.post(f"/api/v1/dashboards/{d['id']}/widgets", headers=auth, json={"dataset_id": ds["id"], **w})
    return d


class Outbox:
    def __init__(self):
        self.sent, self.fail = [], set()

    def __call__(self, to, subject, body, attachments=None):
        if to in self.fail:
            return False, "550 mailbox unavailable"
        self.sent.append({"to": to, "subject": subject, "body": body, "attachments": attachments or []})
        return True, ""


@pytest.fixture()
def outbox(monkeypatch):
    o = Outbox()
    monkeypatch.setattr(mailer, "send_mail", o)
    return o


def body(**kw):
    return {"name": "Weekly revenue", "frequency": "weekly", "time_of_day": "09:30", "weekday": 0, "timezone": "Asia/Kolkata", "formats": ["pdf", "xlsx", "csv"], "recipients": ["a@x.io", "b@x.io"], **kw}


def due(sid):
    with SessionLocal() as db:
        s = db.get(ReportSchedule, sid)
        s.next_run_at, s.running_since = datetime.now(UTC) - timedelta(seconds=3), None
        db.commit()


# ---- pure schedule maths
def test_next_run_daily_weekly_monthly_and_timezones():
    after = datetime(2026, 3, 4, 12, 0, tzinfo=UTC)          # a Wednesday
    assert rs.next_run("daily", "08:00", 0, 1, "UTC", after) == datetime(2026, 3, 5, 8, 0, tzinfo=UTC)
    assert rs.next_run("daily", "13:00", 0, 1, "UTC", after) == datetime(2026, 3, 4, 13, 0, tzinfo=UTC)
    assert rs.next_run("weekly", "09:00", 0, 1, "UTC", after) == datetime(2026, 3, 9, 9, 0, tzinfo=UTC)   # next Monday
    assert rs.next_run("monthly", "09:00", 0, 15, "UTC", after) == datetime(2026, 3, 15, 9, 0, tzinfo=UTC)
    assert rs.next_run("monthly", "09:00", 0, 2, "UTC", after) == datetime(2026, 4, 2, 9, 0, tzinfo=UTC)
    assert rs.next_run("daily", "09:30", 0, 1, "Asia/Kolkata", after) == datetime(2026, 3, 5, 4, 0, tzinfo=UTC)   # +05:30
    assert rs.next_run("daily", "09:00", 0, 1, "UTC", datetime(2026, 3, 4, 9, 0, tzinfo=UTC)) == datetime(2026, 3, 5, 9, 0, tzinfo=UTC)  # strictly after


def test_wall_clock_time_survives_daylight_saving():
    winter = rs.next_run("daily", "08:00", 0, 1, "Europe/London", datetime(2026, 3, 20, 0, 0, tzinfo=UTC))
    summer = rs.next_run("daily", "08:00", 0, 1, "Europe/London", datetime(2026, 4, 20, 0, 0, tzinfo=UTC))
    assert winter.hour == 8 and summer.hour == 7             # 08:00 local = 08:00 UTC in winter, 07:00 UTC in summer


def test_invalid_zone_and_time():
    for bad in ("Mars/Base", "", "../etc"):
        with pytest.raises(Exception):
            rs.zone(bad)
    with pytest.raises(Exception):
        rs.parse_time("25:00")


# ---- API validation
def test_create_validation(client, auth, dash, ds):
    def post(**kw):
        return client.post(API, headers=auth, json=body(dashboard_id=dash["id"], **kw))
    assert post().status_code == 201
    assert post(recipients=[]).status_code == 422
    assert post(recipients=["nope"]).status_code == 422
    assert post(recipients=[f"u{i}@x.io" for i in range(21)]).status_code == 422
    assert post(formats=["docx"]).status_code == 422
    assert post(frequency="hourly").status_code == 422
    assert post(timezone="Mars/Base").status_code == 422
    assert post(time_of_day="9am").status_code == 422
    assert post(day_of_month=31).status_code == 422
    assert client.post(API, headers=auth, json=body()).status_code == 422                                       # no source
    assert client.post(API, headers=auth, json=body(dashboard_id=dash["id"], dataset_id=ds["id"])).status_code == 422   # two sources
    s = post(subject="Hi\nBcc: evil@x.io").json()
    assert "\n" not in s["subject"]


def test_dashboard_report_delivers_all_formats(client, auth, dash, outbox):
    s = client.post(API, headers=auth, json=body(dashboard_id=dash["id"], message="Numbers attached.")).json()
    assert s["next_run_at"] and s["source"]["name"] == "Weekly board"
    r = client.post(f"{API}/{s['id']}/send-now", headers=auth).json()
    assert r["status"] == "success" and [x["email"] for x in r["results"]] == ["a@x.io", "b@x.io"]
    assert len(outbox.sent) == 2
    atts = {n.rsplit(".", 1)[1]: b for n, b, _ in outbox.sent[0]["attachments"]}
    assert set(atts) == {"pdf", "xlsx", "csv"} and atts["pdf"].startswith(b"%PDF")
    wb = load_workbook(io.BytesIO(atts["xlsx"]))
    assert "Summary" in wb.sheetnames and "By region" in wb.sheetnames and "Rows" in wb.sheetnames
    assert pd.read_csv(io.BytesIO(atts["csv"])).columns.tolist() == ["widget", "label", "series", "value"]
    assert "Numbers attached." in outbox.sent[0]["body"] and "Weekly revenue" in outbox.sent[0]["subject"]
    hist = client.get(f"{API}/{s['id']}/deliveries", headers=auth).json()["deliveries"]
    assert hist[0]["trigger"] == "manual" and {a["name"].rsplit(".", 1)[1] for a in hist[0]["attachments"]} == {"pdf", "xlsx", "csv"}


def test_dataset_report(client, auth, ds, outbox, sales_df):
    s = client.post(API, headers=auth, json=body(dataset_id=ds["id"], formats=["pdf", "xlsx", "csv"], recipients=["a@x.io"])).json()
    assert client.post(f"{API}/{s['id']}/send-now", headers=auth).json()["status"] == "success"
    atts = {n.rsplit(".", 1)[1]: b for n, b, _ in outbox.sent[0]["attachments"]}
    assert len(pd.read_csv(io.BytesIO(atts["csv"]))) == len(sales_df)
    assert len(pd.read_excel(io.BytesIO(atts["xlsx"]))) == len(sales_df) and atts["pdf"].startswith(b"%PDF")


def test_partial_failure_retries_only_failed_recipients(client, auth, dash, outbox):
    s = client.post(API, headers=auth, json=body(dashboard_id=dash["id"], formats=["csv"])).json()
    outbox.fail = {"b@x.io"}
    due(s["id"])
    scheduler.tick()
    d = client.get(f"{API}/{s['id']}/deliveries", headers=auth).json()["deliveries"][0]
    assert d["status"] == "partial" and [r["ok"] for r in d["results"]] == [True, False]
    cur = next(x for x in client.get(API, headers=auth).json() if x["id"] == s["id"])
    assert cur["last_status"] == "retrying"
    outbox.sent.clear(); outbox.fail = set()
    due(s["id"])
    scheduler.tick()
    assert [m["to"] for m in outbox.sent] == ["b@x.io"]                          # a@x.io is not emailed twice
    cur = next(x for x in client.get(API, headers=auth).json() if x["id"] == s["id"])
    assert cur["last_status"] == "success" and cur["next_run_at"]


def test_total_failure_retries_then_gives_up_and_notifies(client, auth, dash, outbox):
    s = client.post(API, headers=auth, json=body(dashboard_id=dash["id"], formats=["csv"], recipients=["z@x.io"], name="Doomed")).json()
    outbox.fail = {"z@x.io"}
    states = []
    for _ in range(4):
        due(s["id"]); scheduler.tick()
        states.append(next(x for x in client.get(API, headers=auth).json() if x["id"] == s["id"])["last_status"])
    assert states == ["retrying", "retrying", "retrying", "failed"]
    notes = client.get("/api/v1/integrations/notifications", headers=auth).json()["items"]
    assert any(n["kind"] == "report_failed" and "Doomed" in n["title"] for n in notes)
    cur = next(x for x in client.get(API, headers=auth).json() if x["id"] == s["id"])
    assert cur["next_run_at"]                                                      # keeps its normal schedule after giving up


def test_pause_resume_and_disabled_not_run(client, auth, dash, outbox):
    s = client.post(API, headers=auth, json=body(dashboard_id=dash["id"], formats=["csv"], recipients=["p@x.io"])).json()
    assert client.post(f"{API}/{s['id']}/enabled?enabled=false", headers=auth).json()["next_run_at"] is None
    with SessionLocal() as db:
        x = db.get(ReportSchedule, s["id"]); x.next_run_at = datetime.now(UTC) - timedelta(minutes=1); db.commit()
    scheduler.tick()
    assert not [m for m in outbox.sent if m["to"] == "p@x.io"]
    assert client.post(f"{API}/{s['id']}/enabled?enabled=true", headers=auth).json()["next_run_at"]


def test_claim_is_exclusive(client, auth, dash):
    s = client.post(API, headers=auth, json=body(dashboard_id=dash["id"])).json()
    due(s["id"])
    with SessionLocal() as a, SessionLocal() as b:
        first, second = rs.claim_due(a, 100), rs.claim_due(b, 100)
    assert s["id"] in first and s["id"] not in second


def test_source_deleted_reports_clearly(client, auth, outbox):
    up = client.post("/api/v1/datasets", headers=auth, files={"file": ("sched_tmp.csv", b"a,b\n1,2\n", "text/csv")}).json()
    s = client.post(API, headers=auth, json=body(dataset_id=up["id"], formats=["csv"])).json()
    client.delete(f"/api/v1/datasets/{up['id']}", headers=auth)       # FK cascade removes the schedule with its dataset
    assert client.get(f"{API}/{s['id']}/deliveries", headers=auth).status_code == 404


def test_isolation_and_limits(client, auth, other_auth, dash, ds, outbox):
    s = client.post(API, headers=auth, json=body(dashboard_id=dash["id"])).json()
    for m, u, kw in [("put", f"{API}/{s['id']}", {"json": body(dashboard_id=dash["id"])}), ("delete", f"{API}/{s['id']}", {}), ("post", f"{API}/{s['id']}/send-now", {}),
                     ("get", f"{API}/{s['id']}/deliveries", {}), ("post", f"{API}/{s['id']}/enabled?enabled=false", {})]:
        assert getattr(client, m)(u, headers=other_auth, **kw).status_code == 404, u
    assert client.post(API, headers=other_auth, json=body(dashboard_id=dash["id"])).status_code == 404     # someone else's dashboard
    assert client.post(API, headers=other_auth, json=body(dataset_id=ds["id"])).status_code == 404
    assert client.get(API, headers=other_auth).json() == []
    assert client.get(API).status_code == 401
    rs_ = client.post(API, headers=auth, json=body(dashboard_id=dash["id"], formats=["csv"])).json()
    from backend.app.api.v1 import report_schedules as api
    api._manual.clear()
    codes = [client.post(f"{API}/{rs_['id']}/send-now", headers=auth).status_code for _ in range(api.MANUAL_LIMIT + 1)]
    assert codes[:-1] == [200] * api.MANUAL_LIMIT and codes[-1] == 429
    api._manual.clear()


def test_smtp_message_has_attachments(monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, m): sent.append(m)

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(mailer.appconfig, "get", lambda k, *a: {"host": "h", "port": 25, "from_email": "f@x.io", "from_name": "DP", "use_tls": False, "username": ""})
    ok, err = mailer.send_mail("to@x.io", "Sub\nject", "hello", [("r.pdf", b"%PDF-1", "application/pdf"), ("r.csv", b"a\n1", "text/csv")])
    assert ok, err
    m = sent[0]
    assert [p.get_filename() for p in m.iter_attachments()] == ["r.pdf", "r.csv"] and "\n" not in m["Subject"]
    ok, _ = mailer.send_mail("to@x.io", "plain", "no attachments")
    assert ok and not list(sent[1].iter_attachments())
