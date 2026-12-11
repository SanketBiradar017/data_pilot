"""The AI Pilot end to end: streaming, real tools on real data, confirmation, isolation, idempotency, rate limiting."""
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from backend.app.assistant import service as svc
from backend.tests.conftest import _auth

API = "/api/v1/assistant"


# This module uses its OWN users and data (overriding the shared fixtures) so it passes in any order, next to the rest of the suite.
@pytest.fixture(scope="module")
def auth(client):
    return _auth(client, "pilot-owner@test.io")


@pytest.fixture(scope="module")
def other_auth(client):
    return _auth(client, "pilot-intruder@test.io")


@pytest.fixture(scope="module")
def sales_dataset(client, auth, sales_df):
    r = client.post("/api/v1/datasets", headers=auth, files={"file": ("pilot_sales.csv", sales_df.to_csv(index=False).encode(), "text/csv")})
    assert r.status_code == 201, r.text
    return r.json()


def stream(client, headers, message, **extra):
    """POST /chat/stream and return the parsed NDJSON events."""
    r = client.post(f"{API}/chat/stream", headers=headers, json={"message": message, "request_id": uuid.uuid4().hex, **extra})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/x-ndjson")
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]


def final(events):
    f = [e for e in events if e["type"] == "final"]
    assert f, events
    return f[-1]["message"]


@pytest.fixture(autouse=True)
def _reset_rate():
    svc._hits.clear()
    yield
    svc._hits.clear()


@pytest.fixture
def cid(client, auth, sales_dataset):
    c = client.post(f"{API}/conversations", headers=auth, json={"dataset_id": sales_dataset["id"]}).json()
    yield c["id"]
    client.delete(f"{API}/conversations/{c['id']}", headers=auth)


def test_requires_login(client):
    assert client.post(f"{API}/chat/stream", json={"message": "hi"}).status_code == 401
    assert client.get(f"{API}/conversations").status_code == 401


def test_stream_has_start_deltas_and_final_that_agree(client, auth, cid):
    ev = stream(client, auth, "list my data sources", conversation_id=cid)
    assert ev[0]["type"] == "start" and ev[0]["conversation"]["id"] == cid and ev[-1]["type"] == "final"
    text = "".join(e["text"] for e in ev if e["type"] == "delta")
    assert text.strip() == final(ev)["content"].strip()
    assert "pilot_sales" in text.lower() and "300 rows" in text


def test_navigation_and_theme_are_instant_ui_actions(client, auth, cid):
    m = final(stream(client, auth, "open the SQL editor", conversation_id=cid))
    assert m["payload"]["ui"] == [{"type": "navigate", "to": "/sql"}] and m["payload"]["tool"] == "navigate" and m["content"] == "Opening the SQL editor."
    m = final(stream(client, auth, "switch to dark mode", conversation_id=cid))
    assert "single" in m["content"] and "not available" in m["content"] and not m["payload"].get("ui")   # one theme: nothing to switch
    m = final(stream(client, auth, "open the banana page", conversation_id=cid))
    assert "don't know a page" in m["content"] and not m["payload"].get("ui")


def test_describe_dataset_uses_the_real_data(client, auth, cid, sales_df):
    m = final(stream(client, auth, "describe pilot_sales", conversation_id=cid))
    assert "300 rows" in m["content"] and "revenue" in m["content"].lower()
    assert str(sales_df.order_date.min().date()) in m["content"] and str(sales_df.order_date.max().date()) in m["content"]


def test_data_question_is_answered_with_verified_numbers(client, auth, cid, sales_df):
    m = final(stream(client, auth, "total revenue by region", conversation_id=cid))
    p = m["payload"]
    got = {r["region"]: list(r.values())[1] for r in p["result_rows"]}
    assert got == pytest.approx(sales_df.groupby("region")["revenue"].sum().to_dict())
    assert p["analysis_id"] and p["links"][0]["to"] == f"/history/{p['analysis_id']}" and p["charts"]
    assert all(c["x"] in p["result_columns"] for c in p["charts"])       # no unrelated profile charts


def test_follow_up_uses_the_previous_question(client, auth, cid):
    stream(client, auth, "total revenue", conversation_id=cid)
    m = final(stream(client, auth, "what about South?", conversation_id=cid))
    assert "south" in (m["payload"].get("resolved_question") or "").lower()


def test_autonomous_investigation_is_available_and_never_claims_proof(client, auth, cid):
    ev = stream(client, auth, "what changed in my data?", conversation_id=cid)
    assert any(e["type"] == "status" for e in ev)
    m = final(ev)
    assert m["payload"]["tool"] == "investigate" and m["content"]
    low = m["content"].lower()
    assert "proved" not in low and "proof that" not in low and "caused by" not in low
    assert "not proven causes" in low or "nothing to explain" in low


def test_write_requests_are_refused_and_nothing_runs(client, auth, cid):
    m = final(stream(client, auth, "drop table sales", conversation_id=cid))
    assert "only read" in m["content"] and m["payload"]["tool"] == "reply"
    assert client.get("/api/v1/datasets", headers=auth).json()   # still there


def test_help_comes_from_product_knowledge(client, auth, cid):
    m = final(stream(client, auth, "which file formats can I upload?", conversation_id=cid))
    assert "CSV" in m["content"] and "Parquet" in m["content"]


# ----------------------------------------------------------------------------- confirmation
@pytest.fixture
def scratch(client, auth):
    r = client.post("/api/v1/datasets", headers=auth, files={"file": ("scratch_tmp.csv", b"a,b\n1,2\n3,4\n5,6\n", "text/csv")})
    assert r.status_code == 201, r.text
    d = r.json()
    yield d
    client.delete(f"/api/v1/datasets/{d['id']}", headers=auth)


def exists(client, auth, ds_id):
    return any(d["id"] == ds_id for d in client.get("/api/v1/datasets", headers=auth).json())


def test_delete_needs_an_explicit_yes(client, auth, scratch):
    c = client.post(f"{API}/conversations", headers=auth, json={}).json()["id"]
    m = final(stream(client, auth, "delete data source scratch_tmp", conversation_id=c))
    assert m["payload"]["action"]["tool"] == "delete_dataset" and "cannot be undone" in m["content"]
    assert exists(client, auth, scratch["id"])                                   # proposing is not doing
    m = final(stream(client, auth, "no", conversation_id=c))
    assert "won't do that" in m["content"] and exists(client, auth, scratch["id"])
    stream(client, auth, "delete data source scratch_tmp", conversation_id=c)
    m = final(stream(client, auth, "yes", conversation_id=c))
    assert m["content"].startswith("Deleted") and not exists(client, auth, scratch["id"])


def test_a_stray_yes_does_nothing(client, auth, scratch):
    c = client.post(f"{API}/conversations", headers=auth, json={}).json()["id"]
    m = final(stream(client, auth, "yes", conversation_id=c))
    assert exists(client, auth, scratch["id"]) and m["payload"].get("tool") != "delete_dataset"


def test_confirm_button_endpoint_runs_once(client, auth, scratch):
    c = client.post(f"{API}/conversations", headers=auth, json={}).json()["id"]
    act = final(stream(client, auth, "delete data source scratch_tmp", conversation_id=c))["payload"]["action"]
    r = client.post(f"{API}/actions/{act['id']}/confirm", headers=auth)
    assert r.status_code == 200 and r.json()["status"] == "done" and not exists(client, auth, scratch["id"])
    assert client.post(f"{API}/actions/{act['id']}/confirm", headers=auth).status_code == 409     # cannot run twice


def test_cancel_button_endpoint(client, auth, scratch):
    c = client.post(f"{API}/conversations", headers=auth, json={}).json()["id"]
    act = final(stream(client, auth, "delete data source scratch_tmp", conversation_id=c))["payload"]["action"]
    assert client.post(f"{API}/actions/{act['id']}/cancel", headers=auth).json()["status"] == "cancelled"
    assert exists(client, auth, scratch["id"])
    assert client.post(f"{API}/actions/{act['id']}/confirm", headers=auth).status_code == 409


def test_pending_action_expires(client, auth, scratch):
    from backend.app.db.session import SessionLocal
    from backend.app.models import AssistantAction

    c = client.post(f"{API}/conversations", headers=auth, json={}).json()["id"]
    act = final(stream(client, auth, "delete data source scratch_tmp", conversation_id=c))["payload"]["action"]
    with SessionLocal() as db:
        a = db.get(AssistantAction, act["id"])
        a.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
    stream(client, auth, "yes", conversation_id=c)
    assert exists(client, auth, scratch["id"])
    assert client.post(f"{API}/actions/{act['id']}/confirm", headers=auth).status_code == 409


def test_a_new_request_replaces_the_pending_one(client, auth, scratch):
    c = client.post(f"{API}/conversations", headers=auth, json={}).json()["id"]
    first = final(stream(client, auth, "delete data source scratch_tmp", conversation_id=c))["payload"]["action"]
    final(stream(client, auth, "delete data source scratch_tmp", conversation_id=c))
    assert client.post(f"{API}/actions/{first['id']}/confirm", headers=auth).status_code == 409


# ----------------------------------------------------------------------------- isolation, idempotency, limits
def test_other_users_cannot_see_or_touch_anything(client, auth, other_auth, scratch, cid):
    assert client.get(f"{API}/conversations/{cid}", headers=other_auth).status_code == 404
    assert client.delete(f"{API}/conversations/{cid}", headers=other_auth).status_code == 404
    assert client.post(f"{API}/chat/stream", headers=other_auth, json={"message": "hi", "conversation_id": cid}).status_code == 404
    assert all(c["id"] != cid for c in client.get(f"{API}/conversations", headers=other_auth).json())
    c = client.post(f"{API}/conversations", headers=auth, json={}).json()["id"]
    act = final(stream(client, auth, "delete data source scratch_tmp", conversation_id=c))["payload"]["action"]
    assert client.post(f"{API}/actions/{act['id']}/confirm", headers=other_auth).status_code == 404
    assert client.post(f"{API}/actions/{act['id']}/cancel", headers=other_auth).status_code == 404
    assert exists(client, auth, scratch["id"])
    m = final(stream(client, other_auth, "list my data sources"))                # their own (empty) account, not ours
    assert "scratch_tmp" not in m["content"] and "pilot_sales" not in m["content"].lower()
    assert client.post(f"{API}/conversations", headers=other_auth, json={"dataset_id": scratch["id"]}).status_code == 404   # cannot attach someone else's data


def test_other_user_with_no_data_gets_a_helpful_answer(client, other_auth):
    m = final(stream(client, other_auth, "total revenue by region"))
    assert "no data sources" in m["content"].lower()


def test_repeated_request_id_is_rejected(client, auth, cid):
    rid = uuid.uuid4().hex
    assert client.post(f"{API}/chat/stream", headers=auth, json={"message": "list my data sources", "conversation_id": cid, "request_id": rid}).status_code == 200
    r = client.post(f"{API}/chat/stream", headers=auth, json={"message": "list my data sources", "conversation_id": cid, "request_id": rid})
    assert r.status_code == 409


def test_rate_limit(client, auth, cid, monkeypatch):
    monkeypatch.setattr(svc, "RATE_LIMIT", 3)
    for _ in range(3):
        assert client.post(f"{API}/chat/stream", headers=auth, json={"message": "open reports", "conversation_id": cid}).status_code == 200
    r = client.post(f"{API}/chat/stream", headers=auth, json={"message": "open reports", "conversation_id": cid})
    assert r.status_code == 429 and "too quickly" in r.json()["detail"]


def test_message_validation(client, auth):
    assert client.post(f"{API}/chat/stream", headers=auth, json={"message": ""}).status_code == 422
    assert client.post(f"{API}/chat/stream", headers=auth, json={"message": "x" * 2001}).status_code == 422


# ----------------------------------------------------------------------------- conversations and misc
def test_conversations_lifecycle(client, auth, sales_dataset):
    c = client.post(f"{API}/conversations", headers=auth, json={"dataset_id": sales_dataset["id"]}).json()
    stream(client, auth, "list my data sources", conversation_id=c["id"])
    got = client.get(f"{API}/conversations/{c['id']}", headers=auth).json()
    assert [m["role"] for m in got["messages"]] == ["user", "assistant"] and got["title"] == "list my data sources" and got["pending"] is None
    assert any(x["id"] == c["id"] for x in client.get(f"{API}/conversations", headers=auth).json())
    assert client.delete(f"{API}/conversations/{c['id']}", headers=auth).status_code == 204
    assert client.get(f"{API}/conversations/{c['id']}", headers=auth).status_code == 404


def test_stream_without_conversation_creates_one(client, auth):
    ev = stream(client, auth, "open reports")
    cid = ev[0]["conversation"]["id"]
    assert client.get(f"{API}/conversations/{cid}", headers=auth).status_code == 200
    client.delete(f"{API}/conversations/{cid}", headers=auth)


def test_suggestions_and_warmup(client, auth, other_auth, sales_dataset):
    s = client.get(f"{API}/suggestions", headers=auth).json()
    assert "What changed in my data?" in s and any("revenue" in x.lower() for x in s)
    assert "What can you do?" in client.get(f"{API}/suggestions", headers=other_auth).json()
    assert client.get(f"{API}/warmup", headers=auth).status_code == 204


def test_make_report_after_an_analysis(client, auth, cid):
    stream(client, auth, "total revenue by region", conversation_id=cid)
    m = final(stream(client, auth, "make a pdf report", conversation_id=cid))
    assert m["payload"]["ui"][0]["type"] == "download" and m["payload"]["report_id"]
    assert any(r["id"] == m["payload"]["report_id"] for r in client.get("/api/v1/reports", headers=auth).json())
