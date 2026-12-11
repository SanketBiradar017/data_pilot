import json

from fastapi import APIRouter, Depends, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.assistant import service as svc
from backend.app.core.exceptions import AppError, NotFound
from backend.app.core.security import get_current_user, get_db
from backend.app.models import AssistantAction, AssistantConversation, AssistantMessage, User

router = APIRouter()


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: int | None = None
    request_id: str | None = Field(default=None, max_length=64)
    page: str | None = Field(default=None, max_length=120)
    dataset_id: int | None = None


class NewConversationIn(BaseModel):
    dataset_id: int | None = None


@router.get("/conversations")
def list_conversations(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.scalars(select(AssistantConversation).where(AssistantConversation.owner_id == user.id).order_by(AssistantConversation.updated_at.desc(), AssistantConversation.id.desc()).limit(50))
    return [svc.serialize_conversation(c) for c in rows]


@router.post("/conversations", status_code=201)
def create_conversation(body: NewConversationIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return svc.serialize_conversation(svc.new_conversation(db, user, body.dataset_id))


@router.get("/conversations/{cid}")
def get_conversation(cid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = svc.own(db, user, cid)
    pend = svc.pending_action(db, c)
    return {**svc.serialize_conversation(c), "messages": [svc.serialize_message(m) for m in c.messages],
            "pending": {"id": pend.id, "summary": pend.summary, "tool": pend.tool} if pend else None}


@router.delete("/conversations/{cid}", status_code=204)
def delete_conversation(cid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    db.delete(svc.own(db, user, cid))
    db.commit()


@router.post("/chat/stream")
def chat_stream(body: ChatIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """NDJSON stream: one JSON event per line (start | status | delta | final | error)."""
    svc.check_rate(user.id)                      # rejected before streaming starts, so the client sees a real 429 / 409
    if body.conversation_id:
        svc.own(db, user, body.conversation_id)
    if body.request_id and db.scalar(select(AssistantMessage.id).join(AssistantConversation).where(AssistantMessage.request_id == body.request_id, AssistantConversation.owner_id == user.id)):
        raise AppError("That request was already received.", 409)
    uid = user.id
    gen = svc.chat(uid, body.message, body.conversation_id, body.request_id, body.page, body.dataset_id)
    return StreamingResponse((json.dumps(ev, default=str) + "\n" for ev in gen), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _own_action(db: Session, user: User, aid: str) -> AssistantAction:
    act = db.get(AssistantAction, aid)
    if not act or act.owner_id != user.id:
        raise NotFound("Action not found")
    return act


@router.post("/actions/{aid}/confirm")
def confirm(aid: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    act = _own_action(db, user, aid)
    c = svc.own(db, user, act.conversation_id)
    if svc.pending_action(db, c) is None or act.status != "pending":
        raise AppError("That request is no longer waiting for confirmation.", 409)
    res = svc.execute_action(db, user, act, c)
    m = AssistantMessage(conversation_id=c.id, role="assistant", content=res.text, payload=svc._payload(res, act.tool))
    db.add(m)
    db.commit()
    return {"message": svc.serialize_message(m), "status": act.status}


@router.post("/actions/{aid}/cancel")
def cancel(aid: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    act = _own_action(db, user, aid)
    if act.status != "pending":
        raise AppError("That request is no longer waiting for confirmation.", 409)
    act.status = "cancelled"
    m = AssistantMessage(conversation_id=act.conversation_id, role="assistant", content="Okay, I won't do that. Nothing was changed.", payload={"tool": "cancel"})
    db.add(m)
    db.commit()
    return {"message": svc.serialize_message(m), "status": act.status}


@router.get("/suggestions")
def suggestions(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return svc.suggestions(db, user)


@router.get("/warmup", status_code=204)
def warmup(user: User = Depends(get_current_user)):
    return Response(status_code=204)
