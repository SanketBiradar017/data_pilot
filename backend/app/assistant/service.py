"""The AI Pilot conversation loop.

chat() is a generator of NDJSON events: start | status | delta | final | error. Safety rules enforced here, not by any model:
* everything is scoped to the signed-in user; a conversation or pending action of someone else is "not found";
* anything that changes data becomes a pending AssistantAction and runs only on an explicit yes / Confirm, within 10 minutes;
* a repeated request_id is rejected (409) so a retry can never run an action twice; 20 turns per minute per user."""
from __future__ import annotations

import logging
import re
import secrets
import time
from collections import defaultdict, deque
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.assistant import planner
from backend.app.assistant import tools as T
from backend.app.config import settings
from backend.app.core.exceptions import AppError, NotFound
from backend.app.db.session import SessionLocal
from backend.app.models import AssistantAction, AssistantConversation, AssistantMessage, Dataset, User
from backend.app.services import datasets as ds_svc

log = logging.getLogger(__name__)
RATE_LIMIT, RATE_WINDOW = 20, 60.0
PENDING_MINUTES = 10
_hits: dict[int, deque[float]] = defaultdict(deque)
SLOW = {"ask_data": "Analysing your data…", "investigate": "Scanning every KPI and testing explanations…", "executive_summary": "Preparing the summary…", "make_report": "Building the report…"}


# ------------------------------------------------------------------------------------------------ plumbing
def check_rate(user_id: int, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    q = _hits[user_id]
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        raise AppError(f"You're sending messages too quickly. Please wait a few seconds (limit {RATE_LIMIT} per minute).", 429)
    q.append(now)


def serialize_message(m: AssistantMessage) -> dict:
    return {"id": m.id, "role": m.role, "content": m.content, "payload": m.payload or {}, "created_at": m.created_at.isoformat()}


def serialize_conversation(c: AssistantConversation) -> dict:
    return {"id": c.id, "title": c.title, "dataset_id": c.dataset_id, "created_at": c.created_at.isoformat(), "updated_at": (c.updated_at or c.created_at).isoformat()}


def own(db: Session, user: User, cid: int) -> AssistantConversation:
    c = db.get(AssistantConversation, cid)
    if not c or c.owner_id != user.id:
        raise NotFound("Conversation not found")
    return c


def new_conversation(db: Session, user: User, dataset_id: int | None = None) -> AssistantConversation:
    if dataset_id is not None:
        ds_svc.get_dataset(db, user, dataset_id)   # ownership check
    c = AssistantConversation(owner_id=user.id, dataset_id=dataset_id)
    db.add(c)
    db.commit()
    return c


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def pending_action(db: Session, c: AssistantConversation) -> AssistantAction | None:
    act = db.scalar(select(AssistantAction).where(AssistantAction.conversation_id == c.id, AssistantAction.status == "pending").order_by(AssistantAction.created_at.desc()))
    if act and _aware(act.expires_at) < datetime.now(UTC):
        act.status = "expired"
        db.commit()
        return None
    return act


def _context(db: Session, user: User, c: AssistantConversation, page: str | None, dataset_id: int | None) -> T.Ctx:
    ctx = T.Ctx(db=db, user=user, page=page, dataset_id=dataset_id or c.dataset_id)
    for m in reversed(c.messages):
        p = m.payload or {}
        if m.role == "assistant" and p.get("resolved_question"):
            ctx.prev_question, ctx.prev_dataset_ids = p["resolved_question"], p.get("dataset_ids") or []
            break
    for m in reversed(c.messages):
        if m.role == "assistant" and (m.payload or {}).get("analysis_id"):
            ctx.last_analysis_id = m.payload["analysis_id"]
            break
    return ctx


def _payload(res: T.ToolResult, tool: str) -> dict:
    p: dict = {"tool": tool, "ui": res.ui, "links": res.links, "charts": res.charts}
    d = res.data or {}
    for k in ("analysis_id", "resolved_question", "dataset_ids", "sql", "result_columns", "result_rows", "clarification", "recommendations", "report_id"):
        if d.get(k) is not None:
            p[k] = d[k]
    return p


def execute_action(db: Session, user: User, act: AssistantAction, c: AssistantConversation) -> T.ToolResult:
    """Run a confirmed action. The arguments were validated when it was proposed and are re-validated now."""
    if act.owner_id != user.id:
        raise NotFound("Action not found")
    try:
        tl, parsed = T.validate(act.tool, act.args)
        ctx = T.Ctx(db=db, user=user, dataset_id=c.dataset_id)
        res = tl.run(ctx, parsed)
        act.status, act.result = "done", {"text": res.text}
    except T.ToolError as e:
        act.status, act.result = "failed", {"error": str(e)}
        res = T.ToolResult(str(e))
    db.commit()
    return res


def _chunks(text: str) -> list[str]:
    """Sentence-sized pieces, so the browser can show (and later speak) the reply as it arrives."""
    parts = [p for p in re.split(r"(?<=[.!?])\s+|\n+", text) if p]
    return [p + (" " if i < len(parts) - 1 else "") for i, p in enumerate(parts)] or [text]


# ------------------------------------------------------------------------------------------------ the loop
def chat(user_id: int, message: str, conversation_id: int | None = None, request_id: str | None = None, page: str | None = None, dataset_id: int | None = None) -> Iterator[dict]:
    db = SessionLocal()
    try:
        user = db.get(User, user_id)
        if user is None:
            raise NotFound("User not found")
        c = own(db, user, conversation_id) if conversation_id else new_conversation(db, user, dataset_id)
        if request_id and db.scalar(select(AssistantMessage.id).join(AssistantConversation).where(AssistantMessage.request_id == request_id, AssistantConversation.owner_id == user.id)):
            raise AppError("That request was already received.", 409)
        um = AssistantMessage(conversation_id=c.id, role="user", content=message, payload={}, request_id=request_id)
        db.add(um)
        if c.title == "New chat":
            c.title = message[:60]
        db.commit()
        yield {"type": "start", "conversation": serialize_conversation(c), "user_message": serialize_message(um)}

        ctx = _context(db, user, c, page, dataset_id)
        pend = pending_action(db, c)
        names = [d.name for d in db.scalars(select(Dataset).where(Dataset.owner_id == user.id))]
        pl = planner.plan(message, has_pending=pend is not None, dataset_names=names)
        if pl.kind == "route" and pl.calls and pl.calls[0].tool == "ask_data" and settings.llm_enabled:
            refined = planner.llm_refine(message, names)
            if refined:
                pl.calls = [refined]

        payload: dict = {}
        text = ""
        try:
            if pl.kind == "confirm" and pend:
                res = execute_action(db, user, pend, c)
                text, payload = res.text, _payload(res, pend.tool)
            elif pl.kind == "reply":
                text, payload = pl.reply or "", {"tool": "reply"}
            elif pl.kind == "cancel" and pend:
                pend.status = "cancelled"
                db.commit()
                text, payload = "Okay, I won't do that. Nothing was changed.", {"tool": "cancel"}
            else:
                text, payload = yield from _run_calls(db, user, c, ctx, pl.calls)
        except T.ToolError as e:
            text, payload = str(e), {"tool": "error"}
        except AppError as e:
            text, payload = str(e), {"tool": "error"}
        except Exception:
            log.exception("assistant turn failed")
            text, payload = "Something went wrong while doing that. Please try again.", {"tool": "error"}
            yield {"type": "error", "message": text}

        for ch in _chunks(text):
            yield {"type": "delta", "text": ch}
        am = AssistantMessage(conversation_id=c.id, role="assistant", content=text, payload=payload)
        db.add(am)
        ds_id = (payload.get("dataset_ids") or [None])[0]
        if ds_id:
            c.dataset_id = ds_id
        db.commit()
        yield {"type": "final", "message": serialize_message(am), "conversation": serialize_conversation(c)}
    except AppError as e:
        yield {"type": "error", "message": str(e), "status": e.status_code}
    except NotFound as e:
        yield {"type": "error", "message": str(e), "status": 404}
    finally:
        db.close()


def _run_calls(db: Session, user: User, c: AssistantConversation, ctx: T.Ctx, calls: list[planner.Call]):
    """Run the planned tool calls (a generator so slow tools can announce themselves). Returns (text, payload)."""
    texts: list[str] = []
    payload: dict = {}
    for call in calls[:3]:
        tl, parsed = T.validate(call.tool, call.args)
        if tl.risk == "confirm":
            summary = tl.summary(ctx, parsed) if tl.summary else f"Run {tl.name}?"
            for old in db.scalars(select(AssistantAction).where(AssistantAction.conversation_id == c.id, AssistantAction.status == "pending")):
                old.status = "cancelled"   # only one thing can wait for a yes at a time
            act = AssistantAction(id=secrets.token_hex(16), owner_id=user.id, conversation_id=c.id, tool=tl.name, args=parsed.model_dump(), summary=summary,
                                  expires_at=datetime.now(UTC) + timedelta(minutes=PENDING_MINUTES))
            db.add(act)
            db.commit()
            payload = {"tool": tl.name, "action": {"id": act.id, "tool": tl.name, "summary": summary, "expires_in_minutes": PENDING_MINUTES}}
            return f"{summary} Say “yes” or press Confirm to go ahead, or “no” to cancel.", payload
        if call.tool in SLOW:
            yield {"type": "status", "text": SLOW[call.tool]}
        res = tl.run(ctx, parsed)
        texts.append(res.text)
        payload = _payload(res, call.tool) if not payload else {**payload, "ui": payload.get("ui", []) + res.ui, "links": payload.get("links", []) + res.links, "charts": payload.get("charts", []) + res.charts}
        ctx.last_analysis_id = payload.get("analysis_id") or ctx.last_analysis_id
    return "\n".join(texts), payload


def suggestions(db: Session, user: User) -> list[str]:
    rows = list(db.scalars(select(Dataset).where(Dataset.owner_id == user.id, Dataset.kind == "table").order_by(Dataset.created_at.desc()).limit(1)))
    if not rows:
        return ["What can you do?", "How do I upload data?", "Switch to dark mode"]
    out = ["What changed in my data?", "List my data sources", f"Describe {rows[0].name}", "Give me an executive summary", "Open the SQL editor", "Switch to dark mode"]
    try:
        from backend.app.analytics.roles import detect_roles

        r = detect_roles(ds_svc.load_df(rows[0]))
        if r.get("revenue") and r.get("dimensions"):
            out.insert(1, f"Total {r['revenue']} by {r['dimensions'][0]}")
    except Exception:
        pass
    return out[:6]
