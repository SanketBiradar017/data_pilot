"""Database connection security: host policy (SSRF), URL parsing, statement validation, read-only enforcement, error hygiene."""
import socket
import sqlite3

import pytest

from backend.app.config import settings
from backend.app.core.exceptions import UnsafeQuery
from backend.app.integrations import database as dbi


@pytest.mark.parametrize("host", ["127.0.0.1", "10.1.2.3", "192.168.0.10", "172.16.5.5", "169.254.169.254", "0.0.0.0", "::1", "::ffff:169.254.169.254", "100.64.0.9", "fe80::1", "224.0.0.1"])
def test_internal_hosts_blocked_by_default(host):
    with pytest.raises(dbi.DbError) as e:
        dbi.resolve_host(host, 5432)
    assert e.value.code == "host_blocked"


def test_public_ip_allowed():
    assert dbi.resolve_host("8.8.8.8", 5432) == ["8.8.8.8"]


def test_private_opt_in_never_unlocks_metadata_or_link_local(monkeypatch):
    monkeypatch.setattr(settings, "db_allow_private_hosts", True)
    assert dbi.resolve_host("10.1.2.3", 5432) == ["10.1.2.3"] and dbi.resolve_host("127.0.0.1", 5432) == ["127.0.0.1"]
    for h in ("169.254.169.254", "::ffff:169.254.169.254", "0.0.0.0"):
        with pytest.raises(dbi.DbError):
            dbi.resolve_host(h, 5432)


def test_allow_list_cidr_and_name(monkeypatch):
    monkeypatch.setattr(settings, "db_allowed_hosts", "10.9.0.0/16, warehouse.corp")
    assert dbi.resolve_host("10.9.1.1", 5432) == ["10.9.1.1"]
    with pytest.raises(dbi.DbError):
        dbi.resolve_host("10.8.1.1", 5432)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.77.0.5", 0))])
    assert dbi.resolve_host("warehouse.corp", 5432) == ["10.77.0.5"]
    monkeypatch.setattr(settings, "db_allowed_hosts", "10.9.0.0/16, 169.254.0.0/16")     # even an operator allow-list cannot open link-local
    with pytest.raises(dbi.DbError):
        dbi.resolve_host("169.254.169.254", 5432)


def test_hostname_resolving_to_private_is_blocked(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("8.8.8.8", 0)), (2, 1, 6, "", ("10.0.0.7", 0))])   # one bad address is enough (DNS rebinding tricks)
    with pytest.raises(dbi.DbError):
        dbi.resolve_host("sneaky.example.com", 5432)


@pytest.mark.parametrize("port", [22, 25, 80, 443, 6379, 9200, 0, 70000])
def test_service_ports_blocked(port):
    with pytest.raises(dbi.DbError):
        dbi.resolve_host("8.8.8.8", port)


@pytest.mark.parametrize("host", ["", "a b", "evil.com/../x", "host;rm -rf", "x" * 300])
def test_malformed_hosts(host):
    with pytest.raises(dbi.DbError):
        dbi.resolve_host(host, 5432)


def test_unresolvable_host_message_is_generic(monkeypatch):
    def boom(*a, **k):
        raise socket.gaierror("secret internal detail")
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    with pytest.raises(dbi.DbError) as e:
        dbi.resolve_host("nope.invalid", 5432)
    assert "secret" not in e.value.message


def test_url_parsing():
    s = dbi.spec_from_url("postgres://me:p%40ss@db.example.com:6543/shop?sslmode=require")
    assert (s.dialect, s.host, s.port, s.database, s.username, s.password, s.ssl_mode) == ("postgresql", "db.example.com", 6543, "shop", "me", "p@ss", "require")
    assert dbi.spec_from_url("mysql+mysqldb://u:p@h/db").dialect == "mysql"          # the driver in the URL is ignored: only ours is ever used
    assert dbi.spec_from_url("mariadb://u:p@h/db").dialect == "mysql"
    assert dbi.spec_from_url("mssql+pyodbc://u:p@h/db").dialect == "mssql"
    for bad in ("sqlite:////etc/passwd", "sqlite:///data.db", "oracle://u:p@h/db", "mongodb://h/db", "not a url", "file:///etc/passwd"):
        with pytest.raises(dbi.DbError):
            dbi.spec_from_url(bad)


def test_spec_validation(monkeypatch):
    monkeypatch.setattr(dbi, "resolve_host", lambda h, p: ["8.8.8.8"])
    ok = dbi.validate_spec(dbi.Spec("postgresql", "h.example.com", None, "shop", "me", "pw"))
    assert ok.port == 5432
    for bad in (dbi.Spec("postgresql", "h", None, "", "me", "pw"), dbi.Spec("postgresql", "h", None, "db;drop", "me", "pw"), dbi.Spec("mysql", "h", None, "db", "", "pw"),
                dbi.Spec("mysql", "h", None, "db", "u", "pw", "bogus"), dbi.Spec("oracle", "h"), dbi.Spec("sqlite", sqlite_path="/nonexistent.db")):
        with pytest.raises(dbi.DbError):
            dbi.validate_spec(bad)


GOOD = ["SELECT * FROM t", "select a, count(*) from t group by a order by 2 desc", "WITH x AS (SELECT 1 AS a) SELECT * FROM x", "SELECT 'a;b' AS s FROM t", "SELECT * FROM t -- comment"]
BAD = ["DROP TABLE t", "DELETE FROM t", "UPDATE t SET a=1", "INSERT INTO t VALUES (1)", "SELECT 1; DROP TABLE t", "SELECT * INTO newtable FROM t", "SELECT * FROM t FOR UPDATE",
       "SELECT pg_sleep(100)", "SELECT SLEEP(100)", "SELECT * FROM t WHERE a = (SELECT 1) UNION SELECT pg_read_file('/etc/passwd')", "SELECT lo_import('/etc/passwd')",
       "EXEC xp_cmdshell 'dir'", "SELECT * FROM OPENROWSET('x','y','z')", "SELECT load_file('/etc/passwd')", "SELECT 1 INTO OUTFILE '/tmp/x'", "SELECT @@version", "WAITFOR DELAY '0:0:5'",
       "WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d", "SELECT dblink('x','y')", "COPY t TO '/tmp/x'", "  ", "SELECT set_config('a','b',false)", "CALL p()", "GRANT ALL ON t TO x"]


@pytest.mark.parametrize("sql", GOOD)
def test_validator_accepts_reads(sql):
    dbi.validate_remote_query(sql)


@pytest.mark.parametrize("sql", BAD)
def test_validator_rejects_everything_else(sql):
    with pytest.raises(UnsafeQuery):
        dbi.validate_remote_query(sql)


def test_error_messages_do_not_leak_network_detail():
    cases = {"connection refused to 10.0.0.5:5432": "unreachable", 'FATAL: password authentication failed for user "x"': "auth", "(1045, \"Access denied for user 'u'@'h'\")": "auth",
             "could not translate host name \"db.internal\"": "host", "timeout expired": "timeout", 'database "nope" does not exist': "database", "SSL SYSCALL error": "ssl"}
    for raw, code in cases.items():
        e = dbi.classify_error(Exception(raw))
        assert e.code == code and "10.0.0.5" not in e.message and "db.internal" not in e.message and "'u'@'h'" not in e.message
    assert dbi.classify_error(Exception("weird internal 10.1.1.1 failure")).message == "The database returned an error. Check the connection details."


def test_sqlite_is_opened_read_only(tmp_path):
    f = tmp_path / "a.db"
    con = sqlite3.connect(f); con.execute("create table t(a)"); con.execute("insert into t values (1)"); con.commit(); con.close()
    eng = dbi.make_engine(dbi.Spec("sqlite", sqlite_path=str(f)))
    with eng.connect() as c:
        assert c.exec_driver_sql("select count(*) from t").scalar() == 1
        for stmt in ("insert into t values (2)", "drop table t", "create table x(a)", "update t set a=5", "delete from t"):
            with pytest.raises(Exception):
                c.exec_driver_sql(stmt)
    assert sqlite3.connect(f).execute("select count(*) from t").fetchone()[0] == 1


def test_network_engines_are_configured_read_only_and_pinned(monkeypatch):
    captured = {}
    monkeypatch.setattr(dbi, "resolve_host", lambda h, p: ["93.184.216.34"])
    real = dbi.create_engine
    monkeypatch.setattr(dbi, "create_engine", lambda url, **kw: captured.update(url=url, **kw) or real("sqlite://"))
    dbi.make_engine(dbi.Spec("postgresql", "db.example.com", 5432, "shop", "me", "pw", "require"))
    a = captured["connect_args"]
    assert a["hostaddr"] == "93.184.216.34" and "default_transaction_read_only=on" in a["options"] and "statement_timeout=" in a["options"] and a["sslmode"] == "require"
    assert captured["url"].host == "db.example.com" and captured["url"].drivername == "postgresql+psycopg"
    dbi.make_engine(dbi.Spec("mysql", "db.example.com", 3306, "shop", "me", "pw", "disable"))
    assert captured["connect_args"]["read_timeout"] == settings.db_query_timeout and "ssl" not in captured["connect_args"]
    dbi.make_engine(dbi.Spec("mssql", "db.example.com", 1433, "shop", "me", "pw"))
    assert captured["connect_args"]["timeout"] == settings.db_query_timeout and captured["url"].drivername == "mssql+pymssql"


def test_password_with_special_characters_stays_in_the_url_object(monkeypatch):
    captured = {}
    monkeypatch.setattr(dbi, "resolve_host", lambda h, p: ["93.184.216.34"])
    real = dbi.create_engine
    monkeypatch.setattr(dbi, "create_engine", lambda url, **kw: captured.update(url=url) or real("sqlite://"))
    dbi.make_engine(dbi.Spec("postgresql", "h.example.com", 5432, "d", "u", "p@ss:/w?rd#1"))
    assert captured["url"].password == "p@ss:/w?rd#1" and captured["url"].host == "h.example.com"


def test_driver_values_become_plain_python():
    import decimal
    assert dbi._plain(decimal.Decimal("15.50")) == 15.5 and dbi._plain(b"\x00\xff") == "00ff" and dbi._plain("x") == "x" and dbi._plain(None) is None
