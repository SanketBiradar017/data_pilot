"""Connected-source refresh: pull a Google Sheet, detect changes, swap the dataset data, keep history, retry, and tell the owner on failure.

One entry point (`refresh_dataset`) serves manual, scheduled and retry runs. The scheduler claims a job by an atomic UPDATE on
`running_since`, so two workers (or two server processes) never refresh the same dataset at once."""
from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime, timedelta

import pandas as pd
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.core.exceptions import AppError
from backend.app.core.secrets import decrypt, encrypt
from backend.app.integrations import database as dbi
from backend.app.integrations import google
from backend.app.models import Connection, DatabaseConnection, Dataset, DatasetSource, Notification, RefreshRun, User
from backend.app.services import appconfig, mailer
from backend.app.services import database_sources as dbs
from backend.app.services import datasets as ds_svc

log = logging.getLogger("datapilot.refresh")

INTERVALS = {"off": None, "15m": timedelta(minutes=15), "1h": timedelta(hours=1), "1d": timedelta(days=1), "1w": timedelta(weeks=1)}
VALID_INTERVALS = (*INTERVALS, "1M")
RETRY_DELAYS = [timedelta(minutes=2), timedelta(minutes=10), timedelta(minutes=30)]   # attempts 2..4; after that wait for the next normal slot
CLAIM_TIMEOUT = timedelta(minutes=15)                                                  # a crashed worker's claim expires after this
KEEP_RUNS = 100


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)


def next_after(base: datetime, interval: str) -> datetime | None:
    if interval == "1M":
        y, m = (base.year + (base.month == 12), base.month % 12 + 1)
        day = min(base.day, [31, 29 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1])
        return base.replace(year=y, month=m, day=day)
    d = INTERVALS.get(interval)
    return base + d if d else None


def checksum_of(values: list[list]) -> str:
    h = hashlib.sha256()
    for row in values:
        h.update(repr(row).encode())
    return h.hexdigest()


# ---------------------------------------------------------------- tokens
def access_token(db: Session, conn: Connection) -> str:
    """A valid access token for the connection, refreshing (and re-encrypting) it when close to expiry. A dead grant marks the connection revoked."""
    exp = _aware(conn.expires_at)
    if conn.access_token_enc and exp and exp > _now() + timedelta(seconds=60):
        return decrypt(conn.access_token_enc)
    if not conn.refresh_token_enc:
        conn.status = "revoked"
        db.commit()
        raise google.GoogleAuthError("This Google connection has no refresh permission. Please reconnect your Google account.")
    try:
        tok, exp = google.refresh_access(decrypt(conn.refresh_token_enc))
    except google.GoogleAuthError:
        conn.status = "revoked"
        db.commit()
        raise
    conn.access_token_enc, conn.expires_at, conn.status = encrypt(tok), exp, "active"
    db.commit()
    return tok


def own_connection(db: Session, user: User, connection_id: int) -> Connection:
    c = db.get(Connection, connection_id)
    if not c or c.owner_id != user.id:
        raise AppError("Google connection not found", 404)
    return c


# ---------------------------------------------------------------- core
def pull(db: Session, conn: Connection, spreadsheet_id: str, title: str) -> tuple[pd.DataFrame, list[str], str]:
    values = google.fetch_values(access_token(db, conn), spreadsheet_id, title)
    df, notes = google.values_to_frame(values)
    return df, notes, checksum_of(values)


def _notify(db: Session, ds: Dataset, src: DatasetSource, error: str) -> None:
    title = f"Refresh failed: {ds.name}"
    body = f"The scheduled refresh of '{ds.name}' from {'your database' if src.provider == 'database' else 'Google Sheets'} failed. {error}"
    db.add(Notification(owner_id=ds.owner_id, kind="refresh_failed", title=title, body=body[:1000], link=f"/datasets/{ds.id}"))
    db.commit()
    user = db.get(User, ds.owner_id)
    if user and user.email:
        mailer.send_mail(user.email, title, f"{body}\n\nOpen DataPilot AI to review the refresh history: {appconfig.get('platform')['public_url'].rstrip('/')}/datasets/{ds.id}\n")


def _prune(db: Session, dataset_id: int) -> None:
    ids = db.scalars(select(RefreshRun.id).where(RefreshRun.dataset_id == dataset_id).order_by(RefreshRun.id.desc()).offset(KEEP_RUNS)).all()
    if ids:
        db.query(RefreshRun).filter(RefreshRun.id.in_(ids)).delete(synchronize_session=False)
        db.commit()


def refresh_dataset(db: Session, ds: Dataset, src: DatasetSource, trigger: str = "manual") -> RefreshRun:
    """Run one refresh. Never raises: the outcome is recorded on the run and the source."""
    run = RefreshRun(dataset_id=ds.id, owner_id=ds.owner_id, trigger=trigger, attempt=src.consecutive_failures + 1, rows_before=ds.row_count)
    db.add(run)
    db.commit()
    err = ""
    permanent = False
    try:
        if src.provider == "database":
            dbc = db.get(DatabaseConnection, src.db_connection_id) if src.db_connection_id else None
            if not dbc or dbc.owner_id != ds.owner_id:
                permanent = True
                raise dbi.DbError("The database connection for this dataset was removed. Import the table again to resume refreshing.", "input")
            df, checksum, truncated = dbs.pull_source(db, dbc, src.source_schema, src.source_table, src.source_query, "refresh")
            notes = [f"Only the first {len(df):,} rows were imported."] if truncated else []
            what = "the database"
        else:
            conn = db.get(Connection, src.connection_id) if src.connection_id else None
            if not conn or conn.owner_id != ds.owner_id or conn.status == "revoked":
                permanent = True
                raise google.GoogleAuthError("The Google account for this dataset is disconnected. Reconnect it to resume refreshing.")
            df, notes, checksum = pull(db, conn, src.spreadsheet_id, src.worksheet_title)
            what = "Google Sheets"
        if checksum == src.last_checksum and trigger != "import":
            run.status, run.rows = "unchanged", ds.row_count
            src.last_status = "unchanged"
        else:
            ds_svc.replace_table(db, ds, df, f"Refreshed from {what} ({len(df):,} rows)" + (f". {' '.join(notes)}" if notes else ""))
            src.last_checksum = checksum
            run.status, run.rows = "success", len(df)
            src.last_status = "success"
        src.consecutive_failures, src.last_error = 0, ""
    except google.GoogleAuthError as e:
        err, permanent = e.message, True
    except dbi.DbError as e:
        err, permanent = e.message, e.code in dbs.PERMANENT
    except AppError as e:
        err = e.message
    except Exception as e:  # noqa: BLE001 - a bad sheet must not crash the scheduler
        log.exception("refresh of dataset %s failed", ds.id)
        err = f"Unexpected error: {type(e).__name__}"
    now = _now()
    run.finished_at = now
    src.last_run_at, src.running_since = now, None
    if err:
        run.status, run.error = "failed", err[:500]
        src.last_error = err[:500]
        src.consecutive_failures += 1
        retry = (not permanent) and trigger != "manual" and src.consecutive_failures <= len(RETRY_DELAYS)
        src.last_status = "retrying" if retry else "failed"
        if retry:
            src.next_run_at = now + RETRY_DELAYS[src.consecutive_failures - 1]
        else:
            src.next_run_at = next_after(now, src.interval) if not permanent else None   # a dead grant stops the schedule until the user reconnects
            if src.notify_on_failure and trigger != "manual":
                _notify(db, ds, src, err)
    elif src.interval != "off":
        src.next_run_at = next_after(now, src.interval)
    db.commit()
    _prune(db, ds.id)
    return run


def claim_due(db: Session, limit: int = 5) -> list[int]:
    """Atomically claim up to `limit` due sources. Safe with several workers: only the one whose UPDATE matches wins."""
    now = _now()
    stale = now - CLAIM_TIMEOUT
    ids = db.scalars(select(DatasetSource.dataset_id).where(
        DatasetSource.interval != "off", DatasetSource.next_run_at.is_not(None), DatasetSource.next_run_at <= now,
        (DatasetSource.running_since.is_(None)) | (DatasetSource.running_since < stale)).limit(limit)).all()
    won: list[int] = []
    for i in ids:
        r = db.execute(update(DatasetSource).where(DatasetSource.dataset_id == i, (DatasetSource.running_since.is_(None)) | (DatasetSource.running_since < stale))
                       .values(running_since=now))
        db.commit()
        if r.rowcount:
            won.append(i)
    return won


def run_due(db: Session) -> int:
    n = 0
    for did in claim_due(db):
        ds, src = db.get(Dataset, did), db.get(DatasetSource, did)
        if not ds or not src:
            continue
        refresh_dataset(db, ds, src, "retry" if src.consecutive_failures else "schedule")
        n += 1
    return n


def configure(db: Session, src: DatasetSource, interval: str, notify: bool | None = None) -> None:
    if interval not in VALID_INTERVALS:
        raise AppError("Refresh interval must be one of: off, 15m, 1h, 1d, 1w, 1M", 422)
    src.interval = interval
    if notify is not None:
        src.notify_on_failure = notify
    src.next_run_at = next_after(_now(), interval) if interval != "off" else None
    src.consecutive_failures = 0 if interval == "off" else src.consecutive_failures
    db.commit()
