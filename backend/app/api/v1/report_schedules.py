"""Scheduled report emails. Owner-only; sources must belong to the caller."""
import time

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.exceptions import AppError
from backend.app.core.security import get_current_user, get_db
from backend.app.models import Dashboard, Dataset, ReportDelivery, ReportSchedule, User
from backend.app.services import report_schedules as svc

router = APIRouter()
_manual: dict[int, list[float]] = {}   # "send now" throttle per user
MANUAL_LIMIT, MANUAL_WINDOW = 6, 3600


class ScheduleIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    dashboard_id: int | None = None
    dataset_id: int | None = None
    frequency: str = "weekly"
    time_of_day: str = "08:00"
    weekday: int = Field(0, ge=0, le=6)
    day_of_month: int = Field(1, ge=1, le=28)
    timezone: str = Field("UTC", max_length=64)
    formats: list[str] = Field(default_factory=lambda: ["pdf"], min_length=1, max_length=3)
    recipients: list[str] = Field(min_length=1, max_length=svc.MAX_RECIPIENTS)
    subject: str = Field("", max_length=200)
    message: str = Field("", max_length=500)
    enabled: bool = True

    @field_validator("frequency")
    @classmethod
    def _f(cls, v):
        if v not in svc.FREQUENCIES:
            raise ValueError("frequency must be daily, weekly or monthly")
        return v

    @field_validator("formats")
    @classmethod
    def _fm(cls, v):
        bad = [x for x in v if x not in svc.FORMATS]
        if bad:
            raise ValueError("formats must be pdf, xlsx or csv")
        return list(dict.fromkeys(v))

    @field_validator("recipients")
    @classmethod
    def _r(cls, v):
        out = []
        for e in v:
            e = e.strip().lower()
            if not svc.EMAIL.match(e):
                raise ValueError(f"'{e[:60]}' is not a valid email address")
            if e not in out:
                out.append(e)
        return out

    @field_validator("subject", "message")
    @classmethod
    def _nl(cls, v):
        return v.replace("\r", " ").replace("\n", " ") if v is not None else v   # no header injection through the subject


def _out(s: ReportSchedule, db: Session) -> dict:
    iso = lambda d: None if d is None else (d if d.tzinfo else d.replace(tzinfo=svc.UTC)).isoformat()  # noqa: E731
    src = db.get(Dashboard, s.dashboard_id) if s.dashboard_id else db.get(Dataset, s.dataset_id)
    return {"id": s.id, "name": s.name, "source": {"type": "dashboard" if s.dashboard_id else "dataset", "id": s.dashboard_id or s.dataset_id, "name": src.name if src else "(deleted)"},
            "frequency": s.frequency, "time_of_day": s.time_of_day, "weekday": s.weekday, "day_of_month": s.day_of_month, "timezone": s.timezone, "formats": s.formats,
            "recipients": s.recipients, "subject": s.subject, "message": s.message, "enabled": s.enabled, "next_run_at": iso(s.next_run_at), "last_run_at": iso(s.last_run_at),
            "last_status": s.last_status}


def _own(db: Session, user: User, sid: int) -> ReportSchedule:
    s = db.get(ReportSchedule, sid)
    if not s or s.owner_id != user.id:
        raise AppError("Schedule not found", 404)
    return s


def _apply(db: Session, user: User, s: ReportSchedule, b: ScheduleIn) -> None:
    if bool(b.dashboard_id) == bool(b.dataset_id):
        raise AppError("Choose either a dashboard or a dataset as the report source", 422)
    if b.dashboard_id:
        d = db.get(Dashboard, b.dashboard_id)
        if not d or d.owner_id != user.id:
            raise AppError("Dashboard not found", 404)
    else:
        ds = db.get(Dataset, b.dataset_id)
        if not ds or ds.owner_id != user.id:
            raise AppError("Dataset not found", 404)
        if ds.kind != "table":
            raise AppError("Only table datasets can be scheduled", 422)
    svc.zone(b.timezone)
    svc.parse_time(b.time_of_day)
    s.name, s.dashboard_id, s.dataset_id, s.frequency, s.time_of_day, s.weekday, s.day_of_month = b.name.strip(), b.dashboard_id, b.dataset_id, b.frequency, b.time_of_day, b.weekday, b.day_of_month
    s.timezone, s.formats, s.recipients, s.subject, s.message, s.enabled = b.timezone, b.formats, b.recipients, b.subject.strip(), b.message.strip(), b.enabled
    s.retry_recipients, s.consecutive_failures = [], 0
    svc.schedule_next(s)


@router.get("")
def list_schedules(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return [_out(s, db) for s in db.scalars(select(ReportSchedule).where(ReportSchedule.owner_id == user.id).order_by(ReportSchedule.id.desc())).all()]


@router.post("", status_code=201)
def create(body: ScheduleIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if db.scalar(select(func.count()).select_from(ReportSchedule).where(ReportSchedule.owner_id == user.id)) >= svc.MAX_SCHEDULES:
        raise AppError(f"You can have up to {svc.MAX_SCHEDULES} scheduled reports", 409)
    s = ReportSchedule(owner_id=user.id)
    _apply(db, user, s, body)
    db.add(s)
    db.commit()
    return _out(s, db)


@router.put("/{schedule_id}")
def update(schedule_id: int, body: ScheduleIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = _own(db, user, schedule_id)
    _apply(db, user, s, body)
    db.commit()
    return _out(s, db)


@router.post("/{schedule_id}/enabled")
def set_enabled(schedule_id: int, enabled: bool = Query(), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = _own(db, user, schedule_id)
    s.enabled = enabled
    svc.schedule_next(s)
    db.commit()
    return _out(s, db)


@router.delete("/{schedule_id}", status_code=204)
def delete(schedule_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    db.delete(_own(db, user, schedule_id))
    db.commit()


@router.post("/{schedule_id}/send-now")
def send_now(schedule_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = _own(db, user, schedule_id)
    now = time.time()
    hits = [t for t in _manual.get(user.id, []) if now - t < MANUAL_WINDOW]
    if len(hits) >= MANUAL_LIMIT:
        raise AppError("You have sent a lot of test emails. Please wait a while before sending more.", 429)
    _manual[user.id] = [*hits, now]
    if s.running_since and (svc._now() - svc._aware(s.running_since)) < svc.CLAIM_TIMEOUT:
        raise AppError("This report is already being sent", 409)
    s.running_since = svc._now()
    db.commit()
    run = svc.deliver(db, s, "manual")
    return _delivery_out(run)


def _delivery_out(r: ReportDelivery) -> dict:
    iso = lambda d: None if d is None else (d if d.tzinfo else d.replace(tzinfo=svc.UTC)).isoformat()  # noqa: E731
    return {"id": r.id, "trigger": r.trigger, "status": r.status, "attempt": r.attempt, "results": r.results, "attachments": r.attachments, "error": r.error,
            "started_at": iso(r.started_at), "finished_at": iso(r.finished_at)}


@router.get("/{schedule_id}/deliveries")
def deliveries(schedule_id: int, limit: int = Query(30, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = _own(db, user, schedule_id)
    rows = db.scalars(select(ReportDelivery).where(ReportDelivery.schedule_id == s.id).order_by(ReportDelivery.id.desc()).limit(limit)).all()
    return {"deliveries": [_delivery_out(r) for r in rows]}
