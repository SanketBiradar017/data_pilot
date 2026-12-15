"""Dashboard share links: token handling, access decisions, viewer tokens, unlock throttling.

Security model: the URL token is the only secret needed for a *public* link; it is 256 bits of randomness and stored hashed. A *private* link additionally needs a
signed-in DataPilot user whose email is on the allow-list. Either kind can add a password. Expired or revoked links answer exactly like unknown ones."""
from __future__ import annotations

import hashlib
import secrets
import time
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.core.exceptions import AppError
from backend.app.core.security import ALGORITHM, get_current_user
from backend.app.models import Dashboard, DashboardShare, DashboardWidget, User

VIEWER_PURPOSE = "share_viewer"
VIEWER_HOURS = 2
MAX_SHARES = 20
MAX_EMAILS = 50
FAIL_LIMIT, FAIL_WINDOW = 5, 15 * 60
_fails: dict[str, list[float]] = {}


class Denied(AppError):
    status_code = 403


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def find(db: Session, token: str) -> DashboardShare | None:
    """The share for a token if it is usable right now; None for unknown, revoked or expired (callers answer all three the same way)."""
    if not token or len(token) > 100:
        return None
    s = db.scalar(select(DashboardShare).where(DashboardShare.token_hash == hash_token(token)))
    if not s or s.revoked_at is not None:
        return None
    if s.expires_at and _aware(s.expires_at) <= _now():
        return None
    return s


def optional_user(request: Request, db: Session) -> User | None:
    """The signed-in user if the request carries a valid app token, else None (never raises)."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return None
    from fastapi.security import HTTPAuthorizationCredentials
    try:
        return get_current_user(request, HTTPAuthorizationCredentials(scheme="bearer", credentials=auth[7:]), db)
    except Exception:  # noqa: BLE001 - invalid/expired token = anonymous
        return None


def _pw_stamp(s: DashboardShare) -> str:
    return hashlib.sha256(s.password_hash.encode()).hexdigest()[:10]


def viewer_token(s: DashboardShare) -> str:
    return jwt.encode({"sub": str(s.id), "purpose": VIEWER_PURPOSE, "pv": _pw_stamp(s), "exp": _now() + timedelta(hours=VIEWER_HOURS)}, settings.secret_key, algorithm=ALGORITHM)


def viewer_ok(s: DashboardShare, token: str | None) -> bool:
    if not token:
        return False
    try:
        p = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return False
    return p.get("purpose") == VIEWER_PURPOSE and p.get("sub") == str(s.id) and p.get("pv") == _pw_stamp(s)


def requirement(db: Session, request: Request, s: DashboardShare) -> str | None:
    """What the viewer still has to do before seeing data: 'login' (private link, not on the list), 'password', or None (allowed)."""
    if s.access == "private":
        u = optional_user(request, db)
        ok = u is not None and (u.id == s.owner_id or (u.email or "").lower() in {e.lower() for e in (s.allowed_emails or [])})
        if not ok:
            return "login"
    if s.password_hash and not viewer_ok(s, request.headers.get("x-share-access")):
        return "password"
    return None


def authorize(db: Session, request: Request, token: str) -> DashboardShare:
    s = find(db, token)
    if not s:
        raise AppError("This link is not available.", 404)
    need = requirement(db, request, s)
    if need:
        raise Denied("You need to " + ("sign in with an invited account" if need == "login" else "enter the password") + " to view this dashboard.")
    return s


def throttle_key(request: Request, s: DashboardShare) -> str:
    return f"{s.id}:{request.client.host if request.client else '?'}"


def check_throttle(key: str) -> None:
    now = time.time()
    _fails[key] = [t for t in _fails.get(key, []) if now - t < FAIL_WINDOW]
    if len(_fails[key]) >= FAIL_LIMIT:
        raise AppError("Too many wrong passwords. Try again in 15 minutes.", 429)


def record_fail(key: str) -> None:
    _fails.setdefault(key, []).append(time.time())


def clear_fails(key: str) -> None:
    _fails.pop(key, None)


def touch(db: Session, s: DashboardShare) -> None:
    s.view_count += 1
    s.last_viewed_at = _now()
    db.commit()


def allowed_columns(d: Dashboard, widgets: list[DashboardWidget]) -> set[str]:
    """Columns a viewer may filter on: only those the dashboard itself uses, so filters cannot probe unrelated data."""
    cols = {c["column"] for c in d.filters or []}
    for w in widgets:
        cfg = w.config or {}
        if cfg.get("dimension"):
            cols.add(cfg["dimension"])
        cols.update(cfg.get("drill") or [])
    return cols


def share_out(s: DashboardShare) -> dict:
    iso = lambda d: None if d is None else (d if d.tzinfo else d.replace(tzinfo=UTC)).isoformat()  # noqa: E731
    return {"id": s.id, "label": s.label, "access": s.access, "allowed_emails": s.allowed_emails or [], "has_password": bool(s.password_hash), "expires_at": iso(s.expires_at),
            "can_filter": s.can_filter, "can_drill": s.can_drill, "can_export_pdf": s.can_export_pdf, "revoked_at": iso(s.revoked_at), "token_hint": s.token_hint,
            "view_count": s.view_count, "last_viewed_at": iso(s.last_viewed_at), "created_at": iso(s.created_at),
            "status": "revoked" if s.revoked_at else "expired" if s.expires_at and _aware(s.expires_at) <= _now() else "active"}
