"""Direct database connections: connect, test, discover, query (read-only), import into datasets, history. Everything is scoped to the signed-in user."""
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.analytics.utils import jsonable
from backend.app.config import settings
from backend.app.core.exceptions import AppError
from backend.app.core.secrets import encrypt
from backend.app.core.security import get_current_user, get_db
from backend.app.integrations import database as dbi
from backend.app.models import DatabaseConnection, DatasetSource, DbQueryLog, RefreshRun, User
from backend.app.services import database_sources as dbs
from backend.app.services import datasets as ds_svc
from backend.app.services import entitlements as ent
from backend.app.services import refresh

router = APIRouter()
_hits: dict[int, list[float]] = {}
QUERY_LIMIT, QUERY_WINDOW = 30, 60
SQLITE_MAGIC = b"SQLite format 3\x00"


class ConnIn(BaseModel):
    name: str = Field("", max_length=80)
    url: str | None = Field(None, max_length=1000)          # either a URL ...
    dialect: str | None = None                              # ... or separate fields
    host: str = Field("", max_length=253)
    port: int | None = Field(None, ge=1, le=65535)
    database: str = Field("", max_length=128)
    username: str = Field("", max_length=128)
    password: str = Field("", max_length=512)
    ssl_mode: str = "prefer"

    def spec(self) -> dbi.Spec:
        if self.url:
            return dbi.spec_from_url(self.url)
        base = dbi.ALIASES.get((self.dialect or "").lower())
        if base is None or base == "sqlite":
            raise dbi.DbError("Choose PostgreSQL, MySQL or SQL Server (SQLite files are uploaded).", "input", 422)
        return dbi.Spec(base, self.host, self.port, self.database, self.username, self.password, self.ssl_mode)


def _throttle(user: User) -> None:
    now = time.time()
    hits = [t for t in _hits.get(user.id, []) if now - t < QUERY_WINDOW]
    if len(hits) >= QUERY_LIMIT:
        raise AppError("Too many queries. Please wait a minute.", 429)
    _hits[user.id] = [*hits, now]


@router.get("")
def list_connections(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.scalars(select(DatabaseConnection).where(DatabaseConnection.owner_id == user.id).order_by(DatabaseConnection.id)).all()
    return {"connections": [dbs.out(c) for c in rows], "dialects": [{"id": k, "label": v["label"], "port": v["port"]} for k, v in dbi.DIALECTS.items()],
            "policy": {"allow_private_hosts": settings.db_allow_private_hosts, "query_timeout": settings.db_query_timeout, "query_max_rows": settings.db_query_max_rows,
                       "import_max_rows": settings.db_import_max_rows}}


@router.post("/test")
def test_only(body: ConnIn, user: User = Depends(get_current_user)):
    """Try a connection without saving it."""
    return dbi.test_connection(dbi.validate_spec(body.spec()))


@router.post("", status_code=201)
def create(body: ConnIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    spec = body.spec()
    return dbs.out(dbs.create(db, user, body.name or f"{spec.dialect} {spec.database or spec.host}", spec))


@router.post("/sqlite", status_code=201)
async def create_sqlite(name: str = Form(..., max_length=80), file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    limit = ent.effective_upload_limit_mb(db, user) * 1024 * 1024
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise AppError(f"File exceeds {limit // 1048576} MB limit", 413)
    if not content.startswith(SQLITE_MAGIC):
        raise dbi.DbError("That file is not a SQLite database.", "input", 422)
    folder = settings.upload_directory / "dbconn" / str(user.id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}.db"
    path.write_bytes(content)
    try:
        c = dbs.create(db, user, name, dbi.Spec("sqlite", sqlite_path=str(path), database=Path(file.filename or "database.db").name[:120]))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return dbs.out(c)


class ConnPatch(ConnIn):
    pass


@router.put("/{connection_id}")
def update_connection(connection_id: int, body: ConnPatch, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = dbs.own(db, user, connection_id)
    if c.dialect == "sqlite":
        if body.name:
            c.name = dbi.clean_name(body.name, "Connection name")[:80]
            db.commit()
        return dbs.out(c)
    cur = dbs.spec_of(c)
    new = body.spec() if body.url else dbi.Spec(c.dialect, body.host or c.host, body.port or c.port, body.database or c.database, body.username or c.username,
                                                body.password or cur.password, body.ssl_mode or c.ssl_mode)
    new.dialect = c.dialect if not body.url else new.dialect
    dbi.validate_spec(new)
    info = dbi.test_connection(new)
    name = dbi.clean_name(body.name, "Connection name")[:80] if body.name else c.name
    if name != c.name and db.scalar(select(DatabaseConnection.id).where(DatabaseConnection.owner_id == user.id, DatabaseConnection.name == name)):
        raise AppError("You already have a connection with that name.", 409)
    c.name, c.dialect, c.host, c.port, c.database, c.username, c.ssl_mode = name, new.dialect, new.host, new.port, new.database, new.username, new.ssl_mode
    c.secret_enc = encrypt(json.dumps({"password": new.password})) if new.password else ""
    c.status, c.last_error, c.server_version, c.last_checked_at, c.schema_cache = "ok", "", info["version"], datetime.now(UTC), {}
    db.commit()
    return dbs.out(c)


@router.delete("/{connection_id}", status_code=204)
def disconnect(connection_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = dbs.own(db, user, connection_id)
    # imported datasets keep their data; only the live link (and its schedule) is removed
    db.execute(update(DatasetSource).where(DatasetSource.db_connection_id == c.id).values(interval="off", next_run_at=None, last_status="failed", last_error="Database connection removed"))
    path = c.sqlite_path
    db.delete(c)
    db.commit()
    if path:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:  # Windows may still hold the file briefly; the connection is already gone
            pass
    ds_svc.audit(db, user, "database.disconnect", f"id={connection_id}")


@router.post("/{connection_id}/test")
def retest(connection_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = dbs.own(db, user, connection_id)
    try:
        r = dbs.check(db, c)
    except dbi.DbError as e:
        return {"ok": False, "error": e.message, "code": e.code, "connection": dbs.out(c)}
    return {**r, "connection": dbs.out(c)}


@router.get("/{connection_id}/schema")
def get_schema(connection_id: int, refresh: bool = False, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return dbs.schema(db, dbs.own(db, user, connection_id), refresh)


class QueryIn(BaseModel):
    sql: str = Field(min_length=1, max_length=20000)
    max_rows: int = Field(1000, ge=1, le=10000)


@router.post("/{connection_id}/query")
def run_query(connection_id: int, body: QueryIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = dbs.own(db, user, connection_id)
    _throttle(user)
    try:
        r = dbi.run_select(dbs.spec_of(c), body.sql, min(body.max_rows, settings.db_query_max_rows))
    except Exception as e:  # noqa: BLE001
        err = e if isinstance(e, AppError) else dbi.query_error(e)
        dbs.record(db, c, "query", body.sql, error=err.message)
        raise err from None
    dbs.record(db, c, "query", r["sql"], rows=len(r["rows"]), ms=r["elapsed_ms"])
    return {**r, "rows": jsonable(r["rows"]), "row_count": len(r["rows"]), "max_rows": min(body.max_rows, settings.db_query_max_rows)}


class TableRef(BaseModel):
    schema_name: str = Field("", alias="schema", max_length=128)
    table: str = Field(max_length=128)
    model_config = {"populate_by_name": True}


class ImportIn(BaseModel):
    tables: list[TableRef] = Field(default_factory=list, max_length=20)
    query: str | None = Field(None, max_length=20000)
    name: str | None = Field(None, max_length=120)
    interval: str = "off"
    notify_on_failure: bool = True


@router.post("/{connection_id}/import", status_code=201)
def import_data(connection_id: int, body: ImportIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Copy tables (or the result of a SELECT) into datasets. They then work with everything else: analysis, chat, dashboards, reports, refresh."""
    c = dbs.own(db, user, connection_id)
    if bool(body.tables) == bool(body.query):
        raise AppError("Choose tables to import, or provide a SELECT query (not both).", 422)
    if body.query and not body.name:
        raise AppError("Give the imported query a name.", 422)
    if body.interval not in refresh.VALID_INTERVALS:
        raise AppError("Refresh interval must be one of: off, 15m, 1h, 1d, 1w, 1M", 422)
    jobs = [("", "", body.query, body.name)] if body.query else [(t.schema_name, t.table, "", None) for t in body.tables]
    created, skipped = [], []
    for schema_name, table, query, name in jobs:
        label = f"{c.name} - {table}" if table else name
        try:
            df, checksum, truncated = dbs.pull_source(db, c, schema_name, table, query or "", "import")
        except dbi.DbError as e:
            if len(jobs) == 1:
                raise
            skipped.append({"table": table, "error": e.message})
            continue
        notes = [f"Imported from {dbi.DIALECTS[c.dialect]['label']} connection '{c.name}'"]
        if truncated:
            notes.append(f"Only the first {len(df):,} rows were imported (limit {settings.db_import_max_rows:,}).")
        ds = ds_svc.ingest_frame(db, user, df, name=(label or "database")[:120], source_type="database", original=f"{c.name}/{schema_name + '.' if schema_name and schema_name != 'main' else ''}{table or 'query'}", notes=notes)
        src = DatasetSource(dataset_id=ds.id, owner_id=user.id, provider="database", db_connection_id=c.id, source_schema=schema_name, source_table=table, source_query=query or "",
                            last_checksum=checksum, last_status="success", last_run_at=datetime.now(UTC))
        db.add(src)
        db.add(RefreshRun(dataset_id=ds.id, owner_id=user.id, trigger="import", status="success", rows=ds.row_count, finished_at=datetime.now(UTC)))
        db.commit()
        refresh.configure(db, src, body.interval, body.notify_on_failure)
        created.append(ds_svc.serialize(ds))
    if not created:
        raise AppError("Nothing could be imported: " + "; ".join(f"{s['table']}: {s['error']}" for s in skipped), 422)
    return {"datasets": created, "skipped": skipped}


@router.get("/{connection_id}/history")
def history(connection_id: int, limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = dbs.own(db, user, connection_id)
    rows = db.scalars(select(DbQueryLog).where(DbQueryLog.connection_id == c.id, DbQueryLog.owner_id == user.id).order_by(DbQueryLog.id.desc()).limit(limit)).all()
    iso = lambda d: (d if d.tzinfo else d.replace(tzinfo=UTC)).isoformat()  # noqa: E731
    return {"items": [{"id": r.id, "kind": r.kind, "sql": r.sql, "status": r.status, "rows": r.rows, "duration_ms": r.duration_ms, "error": r.error, "created_at": iso(r.created_at)} for r in rows]}
