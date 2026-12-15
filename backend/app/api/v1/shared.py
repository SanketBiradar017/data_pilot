"""Share management (owner, authenticated) and the viewer API (reached by link token, mostly anonymous).

Viewer endpoints never take a dashboard id: everything is resolved from the token, so a link can only ever show its own dashboard."""
import re
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from backend.app.analytics import widget_query as wq
from backend.app.api.v1.dashboards import own
from backend.app.config import settings  # noqa: F401
from backend.app.core.exceptions import AppError
from backend.app.core.security import get_current_user, get_db, hash_password, verify_password
from backend.app.models import Dashboard, DashboardShare, DashboardWidget, User
from backend.app.services import appconfig, sharing
from backend.app.services import dashboards as svc

manage = APIRouter()    # mounted under /dashboards/{id}/shares (auth required)
viewer = APIRouter()    # mounted under /shared (token in path)
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")


class ShareIn(BaseModel):
    label: str = Field("", max_length=80)
    access: str = "public"
    allowed_emails: list[str] = Field(default_factory=list, max_length=sharing.MAX_EMAILS)
    password: str | None = Field(None, max_length=72)
    expires_in_days: int | None = Field(None, ge=1, le=365)
    can_filter: bool = True
    can_drill: bool = True
    can_export_pdf: bool = False

    @field_validator("access")
    @classmethod
    def _access(cls, v):
        if v not in ("public", "private"):
            raise ValueError("access must be public or private")
        return v

    @field_validator("allowed_emails")
    @classmethod
    def _emails(cls, v):
        out = []
        for e in v:
            e = e.strip().lower()
            if not EMAIL.match(e):
                raise ValueError(f"'{e[:60]}' is not a valid email address")
            if e not in out:
                out.append(e)
        return out


class SharePatch(BaseModel):
    label: str | None = Field(None, max_length=80)
    allowed_emails: list[str] | None = Field(None, max_length=sharing.MAX_EMAILS)
    password: str | None = Field(None, max_length=72)         # "" removes the password
    expires_in_days: int | None = Field(None, ge=0, le=365)   # 0 removes expiry
    can_filter: bool | None = None
    can_drill: bool | None = None
    can_export_pdf: bool | None = None

    _emails = field_validator("allowed_emails")(ShareIn._emails.__func__)  # type: ignore[attr-defined]


def _check_password(p: str | None) -> None:
    if p and len(p) < 6:
        raise AppError("The password must be at least 6 characters", 422)


def _own_share(db: Session, d: Dashboard, share_id: int) -> DashboardShare:
    s = db.get(DashboardShare, share_id)
    if not s or s.dashboard_id != d.id:
        raise AppError("Share link not found", 404)
    return s


def link_for(token: str) -> str:
    return f"{appconfig.get('platform')['public_url'].rstrip('/')}/s/{token}"


@manage.get("")
def list_shares(dashboard_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, _ = own(db, user, dashboard_id)
    rows = db.scalars(select(DashboardShare).where(DashboardShare.dashboard_id == d.id).order_by(DashboardShare.id.desc())).all()
    return [sharing.share_out(s) for s in rows]


@manage.post("", status_code=201)
def create_share(dashboard_id: int, body: ShareIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, ws = own(db, user, dashboard_id)
    if not ws:
        raise AppError("Add at least one widget before sharing this dashboard", 409)
    active = db.scalar(select(func.count()).select_from(DashboardShare).where(DashboardShare.dashboard_id == d.id, DashboardShare.revoked_at.is_(None)))
    if active >= sharing.MAX_SHARES:
        raise AppError(f"A dashboard can have up to {sharing.MAX_SHARES} active share links. Revoke one first.", 409)
    if body.access == "private" and not body.allowed_emails:
        raise AppError("A private link needs at least one invited email address", 422)
    _check_password(body.password)
    token = sharing.new_token()
    s = DashboardShare(dashboard_id=d.id, owner_id=user.id, token_hash=sharing.hash_token(token), token_hint=token[-4:], label=body.label.strip(), access=body.access,
                       allowed_emails=body.allowed_emails if body.access == "private" else [], password_hash=hash_password(body.password) if body.password else "",
                       expires_at=datetime.now(UTC) + timedelta(days=body.expires_in_days) if body.expires_in_days else None,
                       can_filter=body.can_filter, can_drill=body.can_drill, can_export_pdf=body.can_export_pdf)
    db.add(s)
    db.commit()
    return {**sharing.share_out(s), "url": link_for(token), "token": token}    # the only time the token is ever returned


@manage.patch("/{share_id}")
def update_share(dashboard_id: int, share_id: int, body: SharePatch, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, _ = own(db, user, dashboard_id)
    s = _own_share(db, d, share_id)
    if s.revoked_at:
        raise AppError("This link is revoked. Create a new one instead.", 409)
    if body.label is not None:
        s.label = body.label.strip()
    if body.allowed_emails is not None and s.access == "private":
        if not body.allowed_emails:
            raise AppError("A private link needs at least one invited email address", 422)
        s.allowed_emails = body.allowed_emails
    if body.password is not None:
        _check_password(body.password)
        s.password_hash = hash_password(body.password) if body.password else ""   # changing it also signs out everyone who had unlocked the link
    if body.expires_in_days is not None:
        s.expires_at = datetime.now(UTC) + timedelta(days=body.expires_in_days) if body.expires_in_days else None
    for f in ("can_filter", "can_drill", "can_export_pdf"):
        if getattr(body, f) is not None:
            setattr(s, f, getattr(body, f))
    db.commit()
    return sharing.share_out(s)


@manage.delete("/{share_id}", status_code=204)
def revoke_share(dashboard_id: int, share_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    d, _ = own(db, user, dashboard_id)
    s = _own_share(db, d, share_id)
    if not s.revoked_at:
        s.revoked_at = datetime.now(UTC)
        db.commit()


# ---------------------------------------------------------------- viewer
def _load(db: Session, s: DashboardShare) -> tuple[Dashboard, list[DashboardWidget]]:
    d = db.get(Dashboard, s.dashboard_id)
    if not d or d.owner_id != s.owner_id:
        raise AppError("This link is not available.", 404)
    return d, list(db.scalars(select(DashboardWidget).where(DashboardWidget.dashboard_id == d.id)).all())


def _perms(s: DashboardShare) -> dict:
    return {"can_filter": s.can_filter, "can_drill": s.can_drill, "can_export_pdf": s.can_export_pdf}


class ViewIn(BaseModel):
    filters: list[dict] = Field(default_factory=list, max_length=wq.MAX_FILTERS)
    drill: dict[str, list] = Field(default_factory=dict)


def _sanitize(s: DashboardShare, d: Dashboard, ws: list[DashboardWidget], body: ViewIn) -> tuple[list[dict], dict]:
    if body.filters and not s.can_filter:
        raise sharing.Denied("Filtering is turned off for this link.")
    if any(body.drill.values()) and not s.can_drill:
        raise sharing.Denied("Drill-down is turned off for this link.")
    ok = sharing.allowed_columns(d, ws)
    for f in body.filters:
        if not isinstance(f, dict) or f.get("column") not in ok:
            raise sharing.Denied("That filter is not available on this dashboard.")
    ids = {str(w.id) for w in ws}
    return body.filters, {k: v for k, v in body.drill.items() if k in ids}


@viewer.get("/{token}")
def open_share(token: str, request: Request, db: Session = Depends(get_db)):
    s = sharing.find(db, token)
    if not s:
        raise AppError("This link is not available.", 404)
    need = sharing.requirement(db, request, s)
    if need:
        return {"status": "locked", "requires": need}     # 200 on purpose: a 401 would make the app client sign the viewer out
    d, ws = _load(db, s)
    sharing.touch(db, s)
    out = svc.dashboard_out(d, ws)
    return {"status": "ok", "name": out["name"], "description": out["description"], "filters": out["filters"], "widgets": out["widgets"], "permissions": _perms(s)}


class UnlockIn(BaseModel):
    password: str = Field(max_length=72)


@viewer.post("/{token}/unlock")
def unlock(token: str, body: UnlockIn, request: Request, db: Session = Depends(get_db)):
    s = sharing.find(db, token)
    if not s or not s.password_hash:
        raise AppError("This link is not available.", 404)
    key = sharing.throttle_key(request, s)
    sharing.check_throttle(key)
    if not verify_password(body.password, s.password_hash):
        sharing.record_fail(key)
        raise AppError("Wrong password.", 403)
    sharing.clear_fails(key)
    return {"access_token": sharing.viewer_token(s), "expires_in": sharing.VIEWER_HOURS * 3600}


@viewer.post("/{token}/data")
def share_data(token: str, body: ViewIn, request: Request, db: Session = Depends(get_db)):
    s = sharing.authorize(db, request, token)
    d, ws = _load(db, s)
    filters, drill = _sanitize(s, d, ws, body)
    return {"widgets": svc.compute(db, d, ws, filters, drill)}


@viewer.get("/{token}/filter-options")
def share_filter_options(token: str, request: Request, dataset_id: int, column: str = Query(max_length=120), db: Session = Depends(get_db)):
    s = sharing.authorize(db, request, token)
    d, ws = _load(db, s)
    if column not in {c["column"] for c in d.filters or []} or not any(w.dataset_id == dataset_id for w in ws):
        raise sharing.Denied("That filter is not available on this dashboard.")
    return wq.distinct_values(svc.frame(ds_svc_get(db, s.owner_id, dataset_id)), column)


def ds_svc_get(db: Session, owner_id: int, dataset_id: int):
    from backend.app.models import Dataset
    ds = db.get(Dataset, dataset_id)
    if not ds or ds.owner_id != owner_id:
        raise AppError("This link is not available.", 404)
    return ds


@viewer.post("/{token}/export.pdf")
def share_pdf(token: str, body: ViewIn, request: Request, db: Session = Depends(get_db)):
    s = sharing.authorize(db, request, token)
    if not s.can_export_pdf:
        raise sharing.Denied("PDF export is turned off for this link.")
    d, ws = _load(db, s)
    filters, drill = _sanitize(s, d, ws, body)
    results = svc.compute(db, d, ws, filters, drill)
    tmp = Path(tempfile.mkstemp(suffix=".pdf", prefix="shared-")[1])
    svc.render_pdf(tmp, d, ws, results, filters)
    safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in d.name).strip() or "dashboard"
    return FileResponse(tmp, media_type="application/pdf", filename=f"{safe}.pdf", background=BackgroundTask(tmp.unlink, missing_ok=True))
