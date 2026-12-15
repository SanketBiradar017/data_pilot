"""Direct connections to external databases: PostgreSQL, MySQL/MariaDB, SQL Server and (uploaded) SQLite files.

Security model, in layers (any one of them stops a write):
  1. Host policy (SSRF): hostnames are resolved and every address is checked; link-local/metadata, loopback and private ranges are refused unless the
     operator opts in (DB_ALLOW_PRIVATE_HOSTS / DB_ALLOWED_HOSTS). Dangerous service ports are refused. PostgreSQL connects to the vetted IP itself.
  2. Statement validation: one SELECT/WITH statement, no write/DDL/exec keywords, no file/network/sleep functions, no SELECT ... INTO / FOR UPDATE.
  3. Read-only sessions where the engine supports it (PostgreSQL, MySQL, SQLite opened with mode=ro).
  4. Timeouts and hard row caps on every statement.
SQL Server has no session-level read-only switch, so for it layers 1, 2 and 4 apply: connect with a read-only database login.
Raw driver errors are never shown for connection problems (they can reveal network details); they are mapped to short fixed messages."""
from __future__ import annotations

import decimal
import ipaddress
import re
import socket
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import URL, Engine, make_url
from sqlalchemy.pool import NullPool

from backend.app.analytics.sql_engine import validate_read_query
from backend.app.config import settings
from backend.app.core.exceptions import AppError, UnsafeQuery

DIALECTS: dict[str, dict] = {
    "postgresql": {"driver": "postgresql+psycopg", "port": 5432, "label": "PostgreSQL"},
    "mysql": {"driver": "mysql+pymysql", "port": 3306, "label": "MySQL / MariaDB"},
    "mssql": {"driver": "mssql+pymssql", "port": 1433, "label": "Microsoft SQL Server"},
    "sqlite": {"driver": "sqlite", "port": None, "label": "SQLite"},
}
ALIASES = {"postgres": "postgresql", "postgresql": "postgresql", "mysql": "mysql", "mariadb": "mysql", "mssql": "mssql", "sqlserver": "mssql", "sqlite": "sqlite"}
SSL_MODES = ("disable", "prefer", "require", "verify-full")
# Ports of well-known non-database services: a "database" pointed here is almost certainly an SSRF / port-scan attempt.
BLOCKED_PORTS = {20, 21, 22, 23, 25, 53, 69, 80, 110, 111, 119, 123, 135, 137, 139, 143, 161, 389, 443, 445, 465, 514, 587, 631, 636, 873, 993, 995,
                 2049, 2375, 2376, 3389, 5900, 6379, 8080, 8443, 9200, 11211}
SYSTEM_SCHEMAS = {"information_schema", "pg_catalog", "pg_toast", "sys", "performance_schema", "mysql", "guest", "INFORMATION_SCHEMA",
                  "db_owner", "db_accessadmin", "db_securityadmin", "db_ddladmin", "db_backupoperator", "db_datareader", "db_datawriter", "db_denydatareader", "db_denydatawriter"}
MAX_TABLES, MAX_COLUMNS = 300, 200
_NAME = re.compile(r"^[\w .\-$]{1,128}$", re.UNICODE)


class DbError(AppError):
    """A database problem the user can act on. `code` lets the UI and refresh engine tell permanent problems (auth, host policy) from transient ones."""

    status_code = 400

    def __init__(self, message: str, code: str = "error", status_code: int | None = None):
        super().__init__(message, status_code)
        self.code = code


@dataclass
class Spec:
    dialect: str
    host: str = ""
    port: int | None = None
    database: str = ""
    username: str = ""
    password: str = field(default="", repr=False)
    ssl_mode: str = "prefer"
    sqlite_path: str = ""


# ---------------------------------------------------------------- host policy (SSRF)
def _allowed_nets() -> tuple[list, set[str]]:
    nets, names = [], set()
    for item in (x.strip() for x in settings.db_allowed_hosts.split(",") if x.strip()):
        try:
            nets.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            names.add(item.lower())
    return nets, names


def _ip_problem(ip: ipaddress._BaseAddress, allow_private: bool) -> str | None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_unspecified or ip.is_multicast or ip.is_reserved or ip.is_link_local:
        return "That address is not allowed (reserved or link-local ranges, including cloud metadata services, are blocked)."
    if not allow_private and (ip.is_loopback or ip.is_private or (isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"))):
        return ("This server only allows connections to databases on the public internet. "
                "An administrator can allow your network with DB_ALLOWED_HOSTS or DB_ALLOW_PRIVATE_HOSTS.")
    return None


def resolve_host(host: str, port: int | None) -> list[str]:
    """Resolve `host` and return the vetted IP addresses, or raise DbError(code='host_blocked'|'host')."""
    host = (host or "").strip().strip("[]")
    if not host or len(host) > 253 or not re.fullmatch(r"[A-Za-z0-9.\-:_]+", host):
        raise DbError("Enter a valid host name or IP address.", "host", 422)
    if port is not None and (port < 1 or port > 65535 or port in BLOCKED_PORTS):
        raise DbError("That port is not allowed for database connections.", "host_blocked", 422)
    nets, names = _allowed_nets()
    try:
        infos = socket.getaddrinfo(host, port or 0, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        raise DbError("The host name could not be found.", "host") from None
    ips: list[str] = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        hard = ip.is_unspecified or ip.is_multicast or ip.is_link_local or ip.is_reserved      # never allowed, even for allow-listed hosts
        listed = host.lower() in names or any(ip in n for n in nets)
        problem = _ip_problem(ip, True) if hard or listed else _ip_problem(ip, settings.db_allow_private_hosts)
        if problem:
            raise DbError(problem, "host_blocked", 422)
        if str(ip) not in ips:
            ips.append(str(ip))
    if not ips:
        raise DbError("The host name could not be found.", "host")
    return ips


# ---------------------------------------------------------------- spec parsing
def clean_name(v: str, what: str) -> str:
    v = (v or "").strip()
    if not _NAME.match(v):
        raise DbError(f"{what} contains characters that are not allowed.", "input", 422)
    return v


def spec_from_url(url: str) -> Spec:
    """Parse a connection URL. Only our own drivers are used (whatever driver the URL names is ignored), and SQLite is refused: files are uploaded instead."""
    try:
        u = make_url(url.strip())
    except Exception:  # noqa: BLE001
        raise DbError("That connection URL could not be understood. Example: postgresql://user:password@host:5432/database", "input", 422) from None
    base = ALIASES.get(u.drivername.split("+")[0].lower())
    if base is None:
        raise DbError("Supported databases: PostgreSQL, MySQL/MariaDB and SQL Server.", "input", 422)
    if base == "sqlite":
        raise DbError("SQLite databases are connected by uploading the file, not by URL.", "input", 422)
    q = {k.lower(): str(v) for k, v in u.query.items()}
    ssl = q.get("sslmode") or q.get("ssl_mode") or "prefer"
    return Spec(base, u.host or "", u.port, u.database or "", u.username or "", u.password or "", ssl if ssl in SSL_MODES else "prefer")


def validate_spec(spec: Spec) -> Spec:
    if spec.dialect not in DIALECTS:
        raise DbError("Unsupported database type.", "input", 422)
    if spec.dialect == "sqlite":
        if not spec.sqlite_path or not Path(spec.sqlite_path).is_file():
            raise DbError("The SQLite file is missing. Upload it again.", "input", 422)
        return spec
    spec.port = spec.port or DIALECTS[spec.dialect]["port"]
    spec.host = (spec.host or "").strip()
    spec.database = clean_name(spec.database, "Database name") if spec.database else ""
    if spec.dialect in ("postgresql", "mssql") and not spec.database:
        raise DbError("Enter the database name.", "input", 422)
    spec.username = (spec.username or "").strip()[:128]
    if not spec.username:
        raise DbError("Enter the database user name.", "input", 422)
    if len(spec.password) > 512 or "\x00" in spec.password:
        raise DbError("The password is not valid.", "input", 422)
    if spec.ssl_mode not in SSL_MODES:
        raise DbError("Unsupported SSL mode.", "input", 422)
    resolve_host(spec.host, spec.port)
    return spec


# ---------------------------------------------------------------- engines
def _ms(seconds: int) -> int:
    return int(seconds * 1000)


class _TimedConnection(sqlite3.Connection):
    deadline: float = 0.0       # statements are interrupted once this monotonic time passes


def make_engine(spec: Spec, query_timeout: int | None = None) -> Engine:
    """A single-use, read-only, time-limited engine. Re-resolves and re-checks the host every time (DNS can change between saves)."""
    qt = query_timeout or settings.db_query_timeout
    ct = settings.db_connect_timeout
    if spec.dialect == "sqlite":
        validate_spec(spec)
        uri = Path(spec.sqlite_path).resolve().as_uri() + "?mode=ro"

        def creator():
            con = sqlite3.connect(uri, uri=True, timeout=ct, check_same_thread=False, factory=_TimedConnection)
            con.execute("PRAGMA query_only = ON")
            con.set_progress_handler(lambda: 1 if con.deadline and time.monotonic() > con.deadline else 0, 20000)
            return con

        eng = create_engine("sqlite://", creator=creator, poolclass=NullPool)

        @event.listens_for(eng, "engine_connect")
        def _arm(conn):  # noqa: ANN001
            raw = conn.connection.dbapi_connection
            if isinstance(raw, _TimedConnection):
                raw.deadline = time.monotonic() + qt
        return eng

    ips = resolve_host(spec.host, spec.port)
    url = URL.create(DIALECTS[spec.dialect]["driver"], username=spec.username, password=spec.password or None, host=spec.host, port=spec.port, database=spec.database or None)
    args: dict = {}
    if spec.dialect == "postgresql":
        args = {"connect_timeout": ct, "sslmode": spec.ssl_mode, "hostaddr": ips[0],     # connect to the vetted address; `host` is kept for TLS verification
                "options": f"-c statement_timeout={_ms(qt)} -c default_transaction_read_only=on -c idle_in_transaction_session_timeout={_ms(qt)} -c lock_timeout=5000",
                "application_name": "DataPilot AI"}
    elif spec.dialect == "mysql":
        args = {"connect_timeout": ct, "read_timeout": qt, "write_timeout": qt, "charset": "utf8mb4"}
        if spec.ssl_mode != "disable":
            import ssl as _ssl
            ctx = _ssl.create_default_context()
            if spec.ssl_mode != "verify-full":
                ctx.check_hostname, ctx.verify_mode = False, _ssl.CERT_NONE
            args["ssl"] = ctx
    else:  # mssql
        args = {"login_timeout": ct, "timeout": qt, "appname": "DataPilot AI"}
    eng = create_engine(url, poolclass=NullPool, connect_args=args)
    if spec.dialect == "mysql":
        @event.listens_for(eng, "connect")
        def _ro(dbapi_con, _rec):  # noqa: ANN001
            cur = dbapi_con.cursor()
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            for stmt in (f"SET SESSION max_execution_time={_ms(qt)}", f"SET SESSION max_statement_time={qt}"):   # MySQL / MariaDB
                try:
                    cur.execute(stmt)
                    break
                except Exception:  # noqa: BLE001
                    continue
            cur.close()
    return eng


_ERRORS = [
    (("password authentication failed", "access denied", "login failed", "authentication failed", "no password supplied", "role \"", "permission denied for"), ("auth", "The database refused the user name or password.")),
    (("timeout", "timed out", "canceling statement", "max_execution_time", "interrupted", "max_statement_time"), ("timeout", "The database did not answer in time.")),
    (("could not translate host", "name or service not known", "getaddrinfo", "unknown mysql server host", "temporary failure in name resolution", "nodename nor servname"), ("host", "The host name could not be found.")),
    (("connection refused", "can't connect", "cannot connect", "unable to connect", "no route to host", "network is unreachable", "server closed the connection", "adaptive server connection failed"), ("unreachable", "Could not reach the database server. Check the host, port and firewall.")),
    (("does not exist", "unknown database", "cannot open database", "database \""), ("database", "That database name was not found on the server.")),
    (("ssl", "certificate", "tls"), ("ssl", "The secure (SSL/TLS) connection could not be set up. Try a different SSL mode.")),
]


def classify_error(e: Exception) -> DbError:
    if isinstance(e, DbError):
        return e
    msg = str(e).lower()
    for needles, (code, text_) in _ERRORS:
        if any(n in msg for n in needles):
            return DbError(text_, code)
    return DbError("The database returned an error. Check the connection details.", "error")


def query_error(e: Exception) -> DbError:
    """Errors from the user's own SQL: the first line of the database message is useful (syntax, unknown column) and is bounded."""
    if isinstance(e, (DbError, UnsafeQuery)):
        return e if isinstance(e, DbError) else DbError(e.message, "unsafe", 400)
    c = classify_error(e)
    if c.code in ("timeout",):
        return DbError(f"The query ran longer than {settings.db_query_timeout} seconds and was stopped.", "timeout")
    line = re.sub(r"\s+", " ", str(getattr(e, "orig", e)).splitlines()[0] if str(e) else "")[:240]
    if c.code in ("auth", "host", "unreachable", "ssl"):
        return c
    return DbError(f"The database could not run the query: {line}" if line else c.message, "query")


def test_connection(spec: Spec) -> dict:
    t0 = time.perf_counter()
    try:
        eng = make_engine(spec)
        with eng.connect() as c:
            c.exec_driver_sql("SELECT 1").fetchall()
            q = {"postgresql": "SELECT version()", "mysql": "SELECT VERSION()", "mssql": "SELECT @@VERSION", "sqlite": "SELECT sqlite_version()"}[spec.dialect]
            version = str(c.exec_driver_sql(q).scalar() or "")
        eng.dispose()
    except Exception as e:  # noqa: BLE001
        raise classify_error(e) from None
    return {"ok": True, "version": re.sub(r"\s+", " ", version)[:120], "latency_ms": int((time.perf_counter() - t0) * 1000)}


# ---------------------------------------------------------------- discovery
def discover(spec: Spec) -> dict:
    """Schemas, tables/views, columns (type, nullability, primary key) and foreign-key relationships."""
    try:
        eng = make_engine(spec)
        with eng.connect() as conn:
            insp = inspect(conn)
            if spec.dialect == "mysql":
                schemas: list[str | None] = [spec.database or None]
            elif spec.dialect == "sqlite":
                schemas = [None]
            else:
                schemas = [s for s in insp.get_schema_names() if s not in SYSTEM_SCHEMAS and not s.startswith("pg_")]
            out_schemas, rels, count, truncated = [], [], 0, False
            for sch in schemas:
                tables = []
                names = [(n, "table") for n in insp.get_table_names(schema=sch)] + [(n, "view") for n in insp.get_view_names(schema=sch)]
                for name, kind in sorted(names):
                    if count >= MAX_TABLES:
                        truncated = True
                        break
                    count += 1
                    pk = set((insp.get_pk_constraint(name, schema=sch) or {}).get("constrained_columns") or []) if kind == "table" else set()
                    cols = [{"name": c["name"], "type": re.sub(r"\s+", " ", str(c["type"]))[:40], "nullable": bool(c.get("nullable", True)), "pk": c["name"] in pk}
                            for c in insp.get_columns(name, schema=sch)[:MAX_COLUMNS]]
                    tables.append({"name": name, "kind": kind, "columns": cols})
                    if kind == "table":
                        for fk in insp.get_foreign_keys(name, schema=sch):
                            rels.append({"from_schema": sch or "", "from_table": name, "from_columns": fk.get("constrained_columns") or [],
                                         "to_schema": fk.get("referred_schema") or sch or "", "to_table": fk.get("referred_table"), "to_columns": fk.get("referred_columns") or []})
                if tables:
                    out_schemas.append({"name": sch or "main", "tables": tables})
        eng.dispose()
    except Exception as e:  # noqa: BLE001
        raise classify_error(e) from None
    return {"dialect": spec.dialect, "schemas": out_schemas, "relationships": rels, "truncated": truncated, "table_count": count}


# ---------------------------------------------------------------- queries
_REMOTE_FORBIDDEN = re.compile(
    r"\b(into|exec|execute|xp_\w+|sp_\w+|openrowset|opendatasource|openquery|dblink|load_file|outfile|dumpfile|waitfor|sleep|benchmark|pg_sleep|"
    r"lo_import|lo_export|pg_read_\w+|pg_ls_dir|pg_stat_file|set_config|nextval|setval|get_lock|release_lock|sys_exec|sys_eval|fn_\w+|dbms_\w+|utl_\w+)\b"
    r"|\bfor\s+(update|share|no\s+key\s+update)\b|\block\s+in\s+share\s+mode\b|@@|\bxp_", re.I)


def validate_remote_query(sql: str) -> str:
    """The shared read-only validator plus rules that only matter against a real server (SELECT ... INTO creates tables, locking reads, file and sleep functions)."""
    body = validate_read_query(sql)
    no_str = re.sub(r"'(?:[^']|'')*'", "''", body)
    if _REMOTE_FORBIDDEN.search(no_str):
        raise UnsafeQuery("Query uses a feature that is not allowed on connected databases (INTO, locking, system procedures, file or sleep functions).")
    return body


def _wrap_limit(dialect: str, sql: str, n: int) -> str:
    return sql if dialect == "mssql" else f"SELECT * FROM ({sql}) AS _dp LIMIT {n}"


def _plain(v):
    """Driver values that JSON / pandas handle badly (Decimal, bytes) -> plain Python."""
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()[:64]
    return v


def run_select(spec: Spec, sql: str, max_rows: int | None = None, validate: bool = True) -> dict:
    """Run one validated SELECT. -> {columns, rows (list of lists), truncated, elapsed_ms, sql}. Rows beyond max_rows are never fetched."""
    cap = max(1, min(int(max_rows or settings.db_query_max_rows), settings.db_import_max_rows))
    safe = validate_remote_query(sql) if validate else sql
    t0 = time.perf_counter()
    try:
        eng = make_engine(spec)
        with eng.connect() as conn:
            res = conn.exec_driver_sql(_wrap_limit(spec.dialect, safe, cap + 1))
            cols = list(res.keys())
            rows = res.fetchmany(cap + 1)
            res.close()
        eng.dispose()
    except (DbError, UnsafeQuery):
        raise
    except Exception as e:  # noqa: BLE001
        raise query_error(e) from None
    return {"sql": safe, "columns": cols, "rows": [[_plain(v) for v in r] for r in rows[:cap]], "truncated": len(rows) > cap, "elapsed_ms": int((time.perf_counter() - t0) * 1000)}


def _table_exists(spec: Spec, schema: str, table: str) -> bool:
    eng = make_engine(spec)
    try:
        with eng.connect() as conn:
            insp = inspect(conn)
            sch = schema or None
            return table in insp.get_table_names(schema=sch) or table in insp.get_view_names(schema=sch)
    finally:
        eng.dispose()


def table_sql(spec: Spec, schema: str, table: str) -> str:
    """`SELECT * FROM <schema>.<table>` with identifiers quoted by the dialect. The table must exist: names are never trusted as SQL."""
    try:
        if not _table_exists(spec, "" if schema in ("main", "") and spec.dialect in ("sqlite", "mysql") else schema, table):
            raise DbError(f"Table '{table}' was not found in that database.", "table", 404)
    except DbError:
        raise
    except Exception as e:  # noqa: BLE001
        raise classify_error(e) from None
    from sqlalchemy import select
    from sqlalchemy import table as sa_table
    eng = make_engine(spec)
    try:
        sch = None if schema in ("", "main") and spec.dialect in ("sqlite", "mysql") else (schema or None)
        return str(select(text("*")).select_from(sa_table(table, schema=sch)).compile(dialect=eng.dialect, compile_kwargs={"literal_binds": True}))
    finally:
        eng.dispose()


def fetch_frame(spec: Spec, sql: str, max_rows: int | None = None, validate: bool = True) -> tuple[pd.DataFrame, bool]:
    cap = max_rows or settings.db_import_max_rows
    r = run_select(spec, sql, cap, validate)
    df = pd.DataFrame(r["rows"], columns=r["columns"]) if r["rows"] else pd.DataFrame(columns=r["columns"])
    return df, r["truncated"]
