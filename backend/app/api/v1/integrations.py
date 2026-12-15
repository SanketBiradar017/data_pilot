"""Connected data sources: Google account linking, spreadsheet import, refresh schedules and history, in-app notifications.
Every row is scoped to the signed-in user; ids belonging to other users answer 404 (never 403) so existence is not revealed."""
from datetime import UTC, datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.core.exceptions import AppError
from backend.app.core.secrets import decrypt, encrypt
from backend.app.core.security import get_current_user, get_db
from backend.app.integrations import google
from backend.app.models import Connection, Dataset, DatasetSource, Notification, RefreshRun, User
from backend.app.services import appconfig, refresh
from backend.app.services import datasets as ds_svc

router = APIRouter()


def _front(path: str) -> str:
    return appconfig.get("platform")["public_url"].rstrip("/") + path


def _iso(d: datetime | None) -> str | None:
    """ISO-8601 with an explicit UTC offset (SQLite hands back naive datetimes; browsers would read those as local time)."""
    return None if d is None else (d if d.tzinfo else d.replace(tzinfo=UTC)).isoformat()


def _conn_out(c: Connection) -> dict:
    return {"id": c.id, "provider": c.provider, "email": c.account_email, "status": c.status, "connected_at": _iso(c.created_at)}


def _source_out(src: DatasetSource, db: Session | None = None) -> dict:
    iso = _iso
    label = ""
    if src.provider == "database" and db is not None:
        from backend.app.models import DatabaseConnection
        from backend.app.services import database_sources as dbs
        label = dbs.source_label(db.get(DatabaseConnection, src.db_connection_id) if src.db_connection_id else None, src)
    return {"label": label, "dataset_id": src.dataset_id, "provider": src.provider, "connection_id": src.connection_id, "spreadsheet_id": src.spreadsheet_id,
            "spreadsheet_name": src.spreadsheet_name, "worksheet": src.worksheet_title, "interval": src.interval, "notify_on_failure": src.notify_on_failure,
            "next_run_at": iso(src.next_run_at), "last_run_at": iso(src.last_run_at), "last_status": src.last_status, "last_error": src.last_error,
            "consecutive_failures": src.consecutive_failures}


def _own_source(db: Session, user: User, dataset_id: int) -> tuple[Dataset, DatasetSource]:
    ds = ds_svc.get_dataset(db, user, dataset_id)   # 404 for anyone but the owner
    src = db.get(DatasetSource, ds.id)
    if not src or src.owner_id != user.id:
        raise AppError("This dataset is not connected to an external source", 404)
    return ds, src


# ---------------------------------------------------------------- Google account
@router.get("/google/status")
def google_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    conns = db.scalars(select(Connection).where(Connection.owner_id == user.id, Connection.provider == "google").order_by(Connection.id)).all()
    return {"configured": google.configured(), "redirect_uri": google.redirect_uri(), "connections": [_conn_out(c) for c in conns]}


@router.get("/google/connect")
def google_connect(user: User = Depends(get_current_user)):
    return {"url": google.auth_url(user.id)}


@router.get("/google/callback", include_in_schema=False)
def google_callback(code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db)):
    """Browser landing from Google. Unauthenticated by design: identity comes from the signed `state` we issued."""
    def back(result: str) -> RedirectResponse:
        return RedirectResponse(_front(f"/datasets?google={quote(result)}"), status_code=303)

    uid = google.read_state(state)
    if not uid or not db.get(User, uid):
        return back("invalid_state")
    if error or not code:
        return back("denied")
    try:
        t = google.exchange_code(code)
    except AppError:
        return back("failed")
    c = db.scalar(select(Connection).where(Connection.owner_id == uid, Connection.provider == "google", Connection.account_email == t["email"]))
    if not c:
        c = Connection(owner_id=uid, provider="google", account_email=t["email"])
        db.add(c)
    c.access_token_enc, c.expires_at, c.scopes, c.status = encrypt(t["access_token"]), t["expires_at"], t["scopes"], "active"
    if t["refresh_token"]:   # Google only returns one on first consent; keep the old one otherwise
        c.refresh_token_enc = encrypt(t["refresh_token"])
    db.commit()
    # a reconnect revives schedules that stopped because the old grant died
    db.execute(update(DatasetSource).where(DatasetSource.connection_id == c.id, DatasetSource.interval != "off", DatasetSource.next_run_at.is_(None))
               .values(next_run_at=datetime.now(UTC), consecutive_failures=0, last_status="never"))
    db.commit()
    return back("connected")


@router.delete("/google/connections/{connection_id}", status_code=204)
def google_disconnect(connection_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = refresh.own_connection(db, user, connection_id)
    google.revoke(decrypt(c.refresh_token_enc) if c.refresh_token_enc else decrypt(c.access_token_enc) if c.access_token_enc else "")
    db.execute(update(DatasetSource).where(DatasetSource.connection_id == c.id).values(interval="off", next_run_at=None, last_status="failed",
                                                                                      last_error="Google account disconnected"))
    db.delete(c)   # datasets keep their imported data; only the live link is removed
    db.commit()


@router.get("/google/connections/{connection_id}/spreadsheets")
def google_spreadsheets(connection_id: int, q: str = Query("", max_length=80), page_token: str | None = Query(None, max_length=500),
                        db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = refresh.own_connection(db, user, connection_id)
    return google.list_spreadsheets(refresh.access_token(db, c), q, page_token)


@router.get("/google/connections/{connection_id}/spreadsheets/{spreadsheet_id}/worksheets")
def google_worksheets(connection_id: int, spreadsheet_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = refresh.own_connection(db, user, connection_id)
    return google.list_worksheets(refresh.access_token(db, c), spreadsheet_id)


class ImportIn(BaseModel):
    connection_id: int
    spreadsheet_id: str = Field(min_length=10, max_length=120)
    spreadsheet_name: str = Field("", max_length=255)
    worksheets: list[str] = Field(min_length=1, max_length=10)
    name: str | None = Field(None, max_length=120)
    interval: str = "off"
    notify_on_failure: bool = True


@router.post("/google/import", status_code=201)
def google_import(body: ImportIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Import one dataset per selected worksheet and (optionally) keep each in sync."""
    c = refresh.own_connection(db, user, body.connection_id)
    google.check_sheet_id(body.spreadsheet_id)
    if body.interval not in refresh.VALID_INTERVALS:
        raise AppError("Refresh interval must be one of: off, 15m, 1h, 1d, 1w, 1M", 422)
    created = []
    for title in dict.fromkeys(body.worksheets):
        df, notes, checksum = refresh.pull(db, c, body.spreadsheet_id, title)
        base = body.name if body.name and len(body.worksheets) == 1 else f"{body.spreadsheet_name or 'Google Sheet'} - {title}"
        ds = ds_svc.ingest_frame(db, user, df, name=base[:120], source_type="google_sheets", original=f"{body.spreadsheet_name or body.spreadsheet_id} / {title}",
                                 notes=[f"Imported from Google Sheets ({c.account_email})", *notes])
        src = DatasetSource(dataset_id=ds.id, owner_id=user.id, connection_id=c.id, spreadsheet_id=body.spreadsheet_id, spreadsheet_name=body.spreadsheet_name,
                            worksheet_title=title, last_checksum=checksum, last_status="success", last_run_at=datetime.now(UTC))
        db.add(src)
        db.add(RefreshRun(dataset_id=ds.id, owner_id=user.id, trigger="import", status="success", rows=ds.row_count, finished_at=datetime.now(UTC)))
        db.commit()
        refresh.configure(db, src, body.interval, body.notify_on_failure)
        created.append({**ds_svc.serialize(ds), "source": _source_out(src, db)})
    return {"datasets": created}


# ---------------------------------------------------------------- refresh
class SourceIn(BaseModel):
    interval: str
    notify_on_failure: bool = True


@router.get("/sources/{dataset_id}")
def get_source(dataset_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _source_out(_own_source(db, user, dataset_id)[1], db)


@router.put("/sources/{dataset_id}")
def put_source(dataset_id: int, body: SourceIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _, src = _own_source(db, user, dataset_id)
    refresh.configure(db, src, body.interval, body.notify_on_failure)
    return _source_out(src, db)


@router.post("/sources/{dataset_id}/refresh")
def refresh_now(dataset_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ds, src = _own_source(db, user, dataset_id)
    if src.running_since and (datetime.now(UTC) - (src.running_since if src.running_since.tzinfo else src.running_since.replace(tzinfo=UTC))) < refresh.CLAIM_TIMEOUT:
        raise AppError("A refresh is already running for this dataset", 409)
    src.running_since = datetime.now(UTC)
    db.commit()
    run = refresh.refresh_dataset(db, ds, src, "manual")
    return {"run": _run_out(run), "dataset": ds_svc.serialize(ds), "source": _source_out(src, db)}


def _run_out(r: RefreshRun) -> dict:
    return {"id": r.id, "trigger": r.trigger, "status": r.status, "attempt": r.attempt, "rows": r.rows, "rows_before": r.rows_before, "error": r.error,
            "started_at": _iso(r.started_at), "finished_at": _iso(r.finished_at)}


@router.get("/sources/{dataset_id}/history")
def history(dataset_id: int, limit: int = Query(30, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _own_source(db, user, dataset_id)
    rows = db.scalars(select(RefreshRun).where(RefreshRun.dataset_id == dataset_id, RefreshRun.owner_id == user.id).order_by(RefreshRun.id.desc()).limit(limit)).all()
    return {"runs": [_run_out(r) for r in rows]}


# ---------------------------------------------------------------- notifications
def _note_out(n: Notification) -> dict:
    return {"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "link": n.link, "created_at": _iso(n.created_at), "read": n.read_at is not None}


@router.get("/notifications")
def notifications(limit: int = Query(30, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.scalars(select(Notification).where(Notification.owner_id == user.id).order_by(Notification.id.desc()).limit(limit)).all()
    unread = db.query(Notification).filter(Notification.owner_id == user.id, Notification.read_at.is_(None)).count()
    return {"unread": unread, "items": [_note_out(n) for n in rows]}


@router.post("/notifications/read-all", status_code=204)
def read_all(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    db.execute(update(Notification).where(Notification.owner_id == user.id, Notification.read_at.is_(None)).values(read_at=datetime.now(UTC)))
    db.commit()


@router.post("/notifications/{note_id}/read", status_code=204)
def read_one(note_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    n = db.get(Notification, note_id)
    if not n or n.owner_id != user.id:
        raise AppError("Notification not found", 404)
    n.read_at = datetime.now(UTC)
    db.commit()
