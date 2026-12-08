from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import DbSession, require_function
from app.core.errors import ApiError, ErrorCode
from app.core.responses import envelope
from app.services.access import ensure_project_access
from app.services.chat import (
    archive_session,
    create_session,
    get_owned_session,
    get_visible_session,
    list_message_citations,
    list_messages,
    list_sessions,
    session_payload,
    start_turn,
    stream_turn,
)

router = APIRouter(tags=["chat"])

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}


class CreateSessionRequest(BaseModel):
    title: str | None = Field(default=None, max_length=100)


class SendMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


@router.get("/projects/{project_id}/chat/sessions")
def list_chat_sessions(
    project_id: int,
    db: DbSession,
    archived: bool | None = None,
    principal=require_function("qa:use"),
) -> dict:
    return envelope(list_sessions(db, principal, project_id, archived))


@router.post("/projects/{project_id}/chat/sessions", status_code=201)
def create_chat_session(
    project_id: int,
    request: Request,
    db: DbSession,
    body: CreateSessionRequest | None = None,
    principal=require_function("qa:use"),
) -> dict:
    ensure_project_access(db, principal, project_id)

    request.state.audit_target_type = "chat_session"
    request.state.audit_scope = f"project:{project_id}"
    request.state.audit_action = "chat.session.create"

    session = create_session(
        db,
        project_id=project_id,
        user_id=principal.user.id,
        title=body.title if body else None,
    )
    request.state.audit_target_id = str(session.id)
    return envelope(session_payload(session))


@router.get("/chat/sessions/{session_id}/messages")
def list_chat_messages(
    session_id: int,
    db: DbSession,
    principal=require_function("qa:use"),
    page: int = 1,
    page_size: int = 20,
) -> dict:
    session = get_visible_session(db, principal, session_id)
    return envelope(list_messages(db, session, page=page, page_size=page_size))


@router.post("/chat/sessions/{session_id}/messages")
def send_chat_message(
    session_id: int,
    body: SendMessageRequest,
    request: Request,
    db: DbSession,
    principal=require_function("qa:use"),
):
    session = get_owned_session(db, session_id, principal.user.id)
    if session.archived:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "会话已归档，不能继续提问")
    ensure_project_access(db, principal, session.project_id)

    request.state.audit_target_type = "chat_session"
    request.state.audit_target_id = str(session.id)
    request.state.audit_scope = f"project:{session.project_id}"
    request.state.audit_action = "chat.ask"

    _, assistant = start_turn(db, session, body.content)
    return StreamingResponse(
        stream_turn(
            session.id,
            assistant.id,
            body.content,
            user_id=principal.user.id,
            roles=principal.roles,
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.get("/messages/{message_id}/citations")
def list_citations(
    message_id: int,
    db: DbSession,
    principal=require_function("qa:use"),
) -> dict:
    return envelope(list_message_citations(db, principal, message_id))


@router.post("/chat/sessions/{session_id}/archive")
def archive_chat_session(
    session_id: int,
    request: Request,
    db: DbSession,
    principal=require_function("qa:use"),
) -> dict:
    session = archive_session(db, principal, session_id)

    request.state.audit_target_type = "chat_session"
    request.state.audit_target_id = str(session.id)
    request.state.audit_scope = f"project:{session.project_id}"
    request.state.audit_action = "chat.session.archive"
    return envelope(session_payload(session))