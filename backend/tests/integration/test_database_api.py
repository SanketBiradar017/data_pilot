"""Direct database connections end to end, on real SQLite files: connect, discover, read-only queries, import, dashboards, refresh, isolation."""
import sqlite3
import time

import pytest

from backend.app.config import settings
from backend.app.db.session import SessionLocal
from backend.app.integrations import database as dbi
from backend.app.models import DatabaseConnection
from backend.app.services import scheduler
from backend.tests.conftest import _auth

API = "/api/v1/databases"


@pytest.fixture(scope="module")
def auth(client):
    return _auth(client, "dbc-owner@test.io")


@pytest.fixture(scope="module")
def other_auth(client):
    return _auth(client, "dbc-intruder@test.io")


def make_db(path):
    con = sqlite3.connect(path)
    con.executescript("""
        create table customers (id integer primary key, name text not null, region text);
        create table orders (id integer primary key, customer_id integer references customers(id), amount real, status text, placed date);
        create view big_orders as select * from orders where amount > 100;
        create table empty_t (a integer);
    """)
    con.executemany("insert into customers values (?,?,?)", [(1, "Ana", "North"), (2, "Ben", "South"), (3, "Cy", "North"), (4, "Di", "East")])
    con.executemany("insert into orders values (?,?,?,?,?)", [(i, (i % 4) + 1, 20.0 + i * 7, "paid" if i % 3 else "open", f"2024-{1 + i % 6:02d}-{1 + i % 27:02d}") for i in range(1, 121)])
    con.commit(); con.close()


@pytest.fixture(scope="module")
def conn(client, auth, tmp_path_factory):
    p = tmp_path_factory.mktemp("dbc") / "shop.db"
    make_db(p)
    r = client.post(f"{API}/sqlite", headers=auth, data={"name": "Shop"}, files={"file": ("shop.db", p.read_bytes(), "application/octet-stream")})
    assert r.status_code == 201, r.text
    return r.json()


def sqlite_file(conn_id):
    with SessionLocal() as db:
        return db.get(DatabaseConnection, conn_id).sqlite_path


def test_connect_lists_and_hides_secrets(client, auth, conn):
    assert conn["status"] == "ok" and conn["dialect"] == "sqlite" and conn["server_version"]
    lst = client.get(API, headers=auth).json()
    assert [c["name"] for c in lst["connections"]] == ["Shop"] and {d["id"] for d in lst["dialects"]} == {"postgresql", "mysql", "mssql", "sqlite"}
    assert "password" not in str(lst).lower().replace("has_password", "") and "sqlite_path" not in str(lst)
    assert client.post(f"{API}/sqlite", headers=auth, data={"name": "Shop"}, files={"file": ("x.db", open(sqlite_file(conn["id"]), "rb").read())}).status_code == 409   # duplicate name


def test_rejects_non_sqlite_upload(client, auth):
    r = client.post(f"{API}/sqlite", headers=auth, data={"name": "Bad"}, files={"file": ("x.db", b"this is not a database at all")})
    assert r.status_code == 422


def test_discovery_tables_columns_keys_relationships(client, auth, conn):
    s = client.get(f"{API}/{conn['id']}/schema", headers=auth).json()
    tables = {t["name"]: t for sch in s["schemas"] for t in sch["tables"]}
    assert set(tables) == {"customers", "orders", "big_orders", "empty_t"} and tables["big_orders"]["kind"] == "view"
    cols = {c["name"]: c for c in tables["orders"]["columns"]}
    assert cols["id"]["pk"] is True and cols["amount"]["type"].upper().startswith("FLOAT") or cols["amount"]["type"].upper() == "REAL"
    assert cols["customer_id"]["pk"] is False and tables["customers"]["columns"][1]["nullable"] is False
    assert s["relationships"] == [{"from_schema": "", "from_table": "orders", "from_columns": ["customer_id"], "to_schema": "", "to_table": "customers", "to_columns": ["id"]}]
    assert client.get(f"{API}/{conn['id']}/schema", headers=auth).json()["cached_at"]


def test_read_only_queries(client, auth, conn):
    q = lambda sql, **kw: client.post(f"{API}/{conn['id']}/query", headers=auth, json={"sql": sql, **kw})  # noqa: E731
    r = q("select region, count(*) n from customers group by region order by n desc").json()
    assert r["columns"] == ["region", "n"] and r["rows"][0] == ["North", 2] and r["truncated"] is False
    t = q("select * from orders", max_rows=10).json()
    assert t["row_count"] == 10 and t["truncated"] is True                                  # row cap enforced, rest never fetched
    for bad in ("drop table customers", "delete from orders", "update customers set name='x'", "select 1; drop table orders", "insert into customers values (9,'x','y')",
                "attach database '/etc/passwd' as p", "select * into x from customers", "pragma writable_schema=1"):
        assert q(bad).status_code == 400, bad
    with sqlite3.connect(sqlite_file(conn["id"])) as raw:                                    # nothing changed on disk
        assert raw.execute("select count(*) from customers").fetchone()[0] == 4
    err = q("select nope from customers")
    assert err.status_code == 400 and "nope" in err.json()["detail"]


def test_query_timeout(client, auth, conn, monkeypatch):
    monkeypatch.setattr(settings, "db_query_timeout", 1)
    t0 = time.time()
    r = client.post(f"{API}/{conn['id']}/query", headers=auth, json={"sql": "with recursive c(x) as (select 1 union all select x+1 from c where x < 900000000) select count(*) from c"})
    assert r.status_code == 400 and "seconds" in r.json()["detail"] and time.time() - t0 < 10


def test_history_records_everything(client, auth, conn):
    h = client.get(f"{API}/{conn['id']}/history", headers=auth).json()["items"]
    kinds = {i["kind"] for i in h}
    assert {"test", "schema", "query"} <= kinds
    assert any(i["status"] == "error" and i["kind"] == "query" for i in h) and any(i["status"] == "ok" and i["rows"] == 3 for i in h)
    assert all("password" not in i["sql"].lower() for i in h)


def test_import_dashboard_and_refresh(client, auth, conn):
    r = client.post(f"{API}/{conn['id']}/import", headers=auth, json={"tables": [{"schema": "main", "table": "orders"}, {"schema": "main", "table": "customers"}], "interval": "1h"})
    assert r.status_code == 201, r.text
    ds = {d["name"]: d for d in r.json()["datasets"]}
    orders = ds["Shop - orders"]
    assert orders["row_count"] == 120 and orders["source_type"] == "database"
    src = client.get(f"/api/v1/integrations/sources/{orders['id']}", headers=auth).json()
    assert src["provider"] == "database" and src["interval"] == "1h" and "Shop" in src["label"] and "orders" in src["label"]
    # dashboard generated straight from the connected data
    d = client.post("/api/v1/dashboards/auto", headers=auth, json={"dataset_id": orders["id"]}).json()
    types = [w["type"] for w in d["widgets"]]
    assert types.count("kpi") >= 2 and {"line", "bar", "table"} <= set(types)
    res = client.post(f"/api/v1/dashboards/{d['id']}/data", headers=auth, json={}).json()["widgets"]
    assert all(v["kind"] != "error" for v in res.values()), res
    total = next(v for w, v in zip(d["widgets"], res.values(), strict=False) if w["type"] == "kpi" and "amount" in w["title"])
    assert total["value"] == pytest.approx(sum(20.0 + i * 7 for i in range(1, 121)))
    # no change -> unchanged
    assert client.post(f"/api/v1/integrations/sources/{orders['id']}/refresh", headers=auth).json()["run"]["status"] == "unchanged"
    # remote data changes -> refresh picks it up (scheduler path)
    with sqlite3.connect(sqlite_file(conn["id"])) as raw:
        raw.execute("insert into orders values (1000, 1, 999.0, 'paid', '2024-12-01')")
    with SessionLocal() as db:
        from datetime import UTC, datetime, timedelta

        from backend.app.models import DatasetSource
        s = db.get(DatasetSource, orders["id"]); s.next_run_at = datetime.now(UTC) - timedelta(seconds=1); s.running_since = None; db.commit()
    scheduler.tick()
    assert client.get(f"/api/v1/datasets/{orders['id']}", headers=auth).json()["row_count"] == 121
    # remote table disappears -> clear failure, existing data kept
    with sqlite3.connect(sqlite_file(conn["id"])) as raw:
        raw.execute("drop view big_orders"); raw.execute("alter table customers rename to customers_old")
    run = client.post(f"/api/v1/integrations/sources/{ds['Shop - customers']['id']}/refresh", headers=auth).json()["run"]
    assert run["status"] == "failed" and "not found" in run["error"]
    assert client.get(f"/api/v1/datasets/{ds['Shop - customers']['id']}", headers=auth).json()["row_count"] == 4
    with sqlite3.connect(sqlite_file(conn["id"])) as raw:
        raw.execute("alter table customers_old rename to customers")


def test_import_custom_query_and_validation(client, auth, conn):
    ok = client.post(f"{API}/{conn['id']}/import", headers=auth, json={"query": "select region, count(*) as n from customers group by region", "name": "customers by region"})
    assert ok.status_code == 201 and ok.json()["datasets"][0]["row_count"] == 3
    assert client.post(f"{API}/{conn['id']}/import", headers=auth, json={"query": "drop table customers", "name": "x"}).status_code == 400
    assert client.post(f"{API}/{conn['id']}/import", headers=auth, json={"query": "select 1"}).status_code == 422            # needs a name
    assert client.post(f"{API}/{conn['id']}/import", headers=auth, json={}).status_code == 422
    assert client.post(f"{API}/{conn['id']}/import", headers=auth, json={"tables": [{"schema": "main", "table": "customers; drop table orders"}]}).status_code == 404
    assert client.post(f"{API}/{conn['id']}/import", headers=auth, json={"tables": [{"schema": "main", "table": "empty_t"}]}).status_code == 422   # no rows
    assert client.post(f"{API}/{conn['id']}/import", headers=auth, json={"tables": [{"schema": "main", "table": "orders"}], "interval": "5s"}).status_code == 422


def test_isolation(client, auth, other_auth, conn):
    cid = conn["id"]
    for m, u, kw in [("get", f"{API}/{cid}/schema", {}), ("post", f"{API}/{cid}/query", {"json": {"sql": "select 1"}}), ("post", f"{API}/{cid}/import", {"json": {"query": "select 1", "name": "x"}}),
                     ("post", f"{API}/{cid}/test", {}), ("get", f"{API}/{cid}/history", {}), ("delete", f"{API}/{cid}", {}), ("put", f"{API}/{cid}", {"json": {"name": "hijack"}})]:
        assert getattr(client, m)(u, headers=other_auth, **kw).status_code == 404, u
    assert client.get(API, headers=other_auth).json()["connections"] == []
    assert client.get(API).status_code == 401


def test_network_connection_credentials_encrypted_and_ssrf_blocked(client, auth, monkeypatch):
    resp = client.post(API, headers=auth, json={"name": "PG", "dialect": "postgresql", "host": "10.0.0.5", "database": "shop", "username": "u", "password": "SuperSecret!1"})
    assert resp.status_code == 422 and "public internet" in resp.json()["detail"]                     # private host refused
    assert client.post(API, headers=auth, json={"name": "Meta", "url": "postgresql://u:p@169.254.169.254/db"}).status_code == 422
    assert client.post(API, headers=auth, json={"name": "Lite", "url": "sqlite:////etc/passwd"}).status_code == 422
    assert client.post(f"{API}/test", headers=auth, json={"dialect": "mysql", "host": "127.0.0.1", "database": "d", "username": "u", "password": "p"}).status_code == 422
    monkeypatch.setattr(dbi, "resolve_host", lambda h, p: ["93.184.216.34"])
    monkeypatch.setattr(dbi, "test_connection", lambda spec: {"ok": True, "version": "PostgreSQL 16.1", "latency_ms": 12})
    r = client.post(API, headers=auth, json={"name": "PG", "dialect": "postgresql", "host": "db.example.com", "database": "shop", "username": "u", "password": "SuperSecret!1"})
    assert r.status_code == 201, r.text
    assert "SuperSecret" not in r.text and r.json()["has_password"] is True
    with SessionLocal() as db:
        row = db.get(DatabaseConnection, r.json()["id"])
        assert "SuperSecret" not in row.secret_enc and row.secret_enc.startswith("gAAAA") and dbi.Spec("postgresql").password == ""
    from backend.app.services import database_sources as dbs
    with SessionLocal() as db:
        assert dbs.spec_of(db.get(DatabaseConnection, r.json()["id"])).password == "SuperSecret!1"
    assert "SuperSecret" not in client.get(API, headers=auth).text
    # a connection that fails its test is never saved
    monkeypatch.setattr(dbi, "test_connection", lambda spec: (_ for _ in ()).throw(dbi.DbError("The database refused the user name or password.", "auth")))
    bad = client.post(API, headers=auth, json={"name": "Bad", "url": "mysql://u:wrong@db.example.com/shop"})
    assert bad.status_code == 400 and "refused" in bad.json()["detail"]
    assert "Bad" not in [c["name"] for c in client.get(API, headers=auth).json()["connections"]]
    # editing keeps the stored password when none is sent
    monkeypatch.setattr(dbi, "test_connection", lambda spec: {"ok": True, "version": "PostgreSQL 16.1", "latency_ms": 5})
    up = client.put(f"{API}/{r.json()['id']}", headers=auth, json={"host": "db2.example.com"})
    assert up.status_code == 200 and up.json()["host"] == "db2.example.com"
    with SessionLocal() as db:
        assert dbs.spec_of(db.get(DatabaseConnection, r.json()["id"])).password == "SuperSecret!1"
    assert client.delete(f"{API}/{r.json()['id']}", headers=auth).status_code == 204


def test_legacy_url_import_also_blocks_internal_hosts(client, auth):
    for url in ("postgresql+psycopg://u:p@169.254.169.254/db", "mysql+pymysql://u:p@10.0.0.9/db"):
        r = client.post("/api/v1/datasets/from-sql", headers=auth, json={"url": url, "table": "t", "name": "x"})
        assert r.status_code == 422 and ("not allowed" in r.json()["detail"] or "public internet" in r.json()["detail"])


def test_disconnect_keeps_imported_data_and_stops_refresh(client, auth, conn):
    ds = client.get("/api/v1/datasets", headers=auth).json()
    orders = next(d for d in ds if d["name"] == "Shop - orders")
    assert client.delete(f"{API}/{conn['id']}", headers=auth).status_code == 204
    assert client.get(f"/api/v1/datasets/{orders['id']}", headers=auth).json()["row_count"] == 121
    s = client.get(f"/api/v1/integrations/sources/{orders['id']}", headers=auth).json()
    assert s["interval"] == "off" and s["next_run_at"] is None
    run = client.post(f"/api/v1/integrations/sources/{orders['id']}/refresh", headers=auth).json()["run"]
    assert run["status"] == "failed" and "removed" in run["error"]
