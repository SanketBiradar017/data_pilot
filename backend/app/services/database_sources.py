"""Saved database connections: encrypted credentials, schema cache, query history, and pulling tables into datasets (initial import and scheduled refresh)."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.core.exceptions import AppError
from backend.app.core.secrets import decrypt, encrypt
from backend.app.integrations import database as dbi
from backend.app.models import DatabaseConnection, Dataset, DatasetSource, DbQueryLog, User

log = logging.getLogger("datapilot.database")
PERMANENT = {"auth", "host_blocked", "input", "table", "database", "unsafe"}   # retrying will not help until the user changes something
KEEP_LOGS = 200


def _now() -> datetime:
    return datetime.now(UTC)


def own(db: Session, user: User, connection_id: int) -> DatabaseConnection:
    c = db.get(DatabaseConnection, connection_id)
    if not c or c.owner_id != user.id:
        raise AppError("Database connection not found", 404)
    return c


def spec_of(c: DatabaseConnection) -> dbi.Spec:
    pw = ""
    if c.secret_enc:
        try:
            pw = json.loads(decrypt(c.secret_enc)).get("password", "")
        except Exception:  # noqa: BLE001
            log.warning("could not decrypt credentials of connection %s", c.id)
    return dbi.Spec(c.dialect, c.host, c.port, c.database, c.username, pw, c.ssl_mode, c.sqlite_path)


def record(db: Session, c: DatabaseConnection, kind: str, sql: str = "", error: str = "", rows: int | None = None, ms: int = 0) -> None:
    db.add(DbQueryLog(connection_id=c.id, owner_id=c.owner_id, kind=kind, sql=sql[:2000], status="error" if error else "ok", rows=rows, duration_ms=ms, error=error[:300]))
    db.commit()
    old = db.scalars(select(DbQueryLog.id).where(DbQueryLog.connection_id == c.id).order_by(DbQueryLog.id.desc()).offset(KEEP_LOGS)).all()
    if old:
        db.query(DbQueryLog).filter(DbQueryLog.id.in_(old)).delete(synchronize_session=False)
        db.commit()


def out(c: DatabaseConnection) -> dict:
    iso = lambda d: None if d is None else (d if d.tzinfo else d.replace(tzinfo=UTC)).isoformat()  # noqa: E731
    return {"id": c.id, "name": c.name, "dialect": c.dialect, "label": dbi.DIALECTS[c.dialect]["label"], "host": c.host, "port": c.port, "database": c.database or (Path(c.sqlite_path).name if c.sqlite_path else ""),
            "username": c.username, "ssl_mode": c.ssl_mode, "status": c.status, "last_error": c.last_error, "last_checked_at": iso(c.last_checked_at),
            "server_version": c.server_version, "created_at": iso(c.created_at), "has_password": bool(c.secret_enc)}


def check(db: Session, c: DatabaseConnection) -> dict:
    """Test a saved connection and store the result as its status."""
    t0 = time.perf_counter()
    try:
        r = dbi.test_connection(spec_of(c))
        c.status, c.last_error, c.server_version = "ok", "", r["version"]
        record(db, c, "test", "", ms=r["latency_ms"])
    except dbi.DbError as e:
        c.status, c.last_error = "error", e.message
        record(db, c, "test", "", error=e.message, ms=int((time.perf_counter() - t0) * 1000))
        c.last_checked_at = _now()
        db.commit()
        raise
    c.last_checked_at = _now()
    db.commit()
    return r


def create(db: Session, user: User, name: str, spec: dbi.Spec) -> DatabaseConnection:
    name = dbi.clean_name(name, "Connection name")[:80]
    if db.scalar(select(DatabaseConnection.id).where(DatabaseConnection.owner_id == user.id, DatabaseConnection.name == name)):
        raise AppError("You already have a connection with that name.", 409)
    if len(db.scalars(select(DatabaseConnection.id).where(DatabaseConnection.owner_id == user.id)).all()) >= settings.db_max_connections_per_user:
        raise AppError(f"You can save up to {settings.db_max_connections_per_user} database connections.", 409)
    dbi.validate_spec(spec)
    info = dbi.test_connection(spec)      # a connection is only saved if it works
    c = DatabaseConnection(owner_id=user.id, name=name, dialect=spec.dialect, host=spec.host, port=spec.port, database=spec.database, username=spec.username, ssl_mode=spec.ssl_mode,
                           secret_enc=encrypt(json.dumps({"password": spec.password})) if spec.password else "", sqlite_path=spec.sqlite_path,
                           status="ok", server_version=info["version"], last_checked_at=_now())
    db.add(c)
    db.commit()
    record(db, c, "test", ms=info["latency_ms"])
    return c


def schema(db: Session, c: DatabaseConnection, refresh: bool = False) -> dict:
    if c.schema_cache and not refresh:
        return {**c.schema_cache, "cached_at": c.schema_cached_at.isoformat() if c.schema_cached_at else None}
    t0 = time.perf_counter()
    try:
        s = dbi.discover(spec_of(c))
    except dbi.DbError as e:
        c.status, c.last_error = "error", e.message
        record(db, c, "schema", error=e.message, ms=int((time.perf_counter() - t0) * 1000))
        raise
    c.schema_cache, c.schema_cached_at, c.status, c.last_error = s, _now(), "ok", ""
    record(db, c, "schema", rows=s["table_count"], ms=int((time.perf_counter() - t0) * 1000))
    return {**s, "cached_at": c.schema_cached_at.isoformat()}


def frame_checksum(df: pd.DataFrame) -> str:
    h = hashlib.sha256()
    h.update(json.dumps([str(x) for x in df.columns]).encode())
    h.update(str(len(df)).encode())
    if len(df.columns):
        h.update(pd.util.hash_pandas_object(df.astype(str), index=False).values.tobytes())
    return h.hexdigest()


def _sql_for(spec: dbi.Spec, schema_name: str, table: str, query: str) -> str:
    return dbi.validate_remote_query(query) if query else dbi.table_sql(spec, schema_name, table)


def pull_source(db: Session, c: DatabaseConnection, schema_name: str, table: str, query: str, kind: str) -> tuple[pd.DataFrame, str, bool]:
    """Fetch the table / query result as a frame (row-capped). Logs the attempt. -> (frame, checksum, truncated)."""
    spec = spec_of(c)
    t0 = time.perf_counter()
    sql = ""
    try:
        sql = _sql_for(spec, schema_name, table, query)
        df, truncated = dbi.fetch_frame(spec, sql, settings.db_import_max_rows, validate=False)
    except Exception as e:  # noqa: BLE001
        err = e if isinstance(e, dbi.DbError) else dbi.query_error(e)
        c.status, c.last_error = ("error", err.message) if getattr(err, "code", "") not in ("query", "unsafe", "table") else (c.status, c.last_error)
        record(db, c, kind, sql or query or f"{schema_name}.{table}", error=err.message, ms=int((time.perf_counter() - t0) * 1000))
        raise err from None
    if df.empty:
        err = dbi.DbError("The table or query returned no rows.", "empty", 422)
        record(db, c, kind, sql, error=err.message, rows=0, ms=int((time.perf_counter() - t0) * 1000))
        raise err
    c.status, c.last_error = "ok", ""
    record(db, c, kind, sql, rows=len(df), ms=int((time.perf_counter() - t0) * 1000))
    return df, frame_checksum(df), truncated


def source_label(c: DatabaseConnection | None, src: DatasetSource) -> str:
    where = src.source_query[:60] + "…" if src.source_query else ".".join(x for x in (src.source_schema, src.source_table) if x and x != "main")
    return f"{c.name if c else 'disconnected'} · {where}"


def dataset_for(db: Session, owner_id: int, name: str) -> Dataset | None:
    return db.scalar(select(Dataset).where(Dataset.owner_id == owner_id, Dataset.name == name))
