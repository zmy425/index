from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.authz import get_policy
from app.core.errors import ApiError, ErrorCode
from app.db.enums import MessageRole, ParseStatus
from app.db.models import ChatMessage, ChatSession, Citation, Material
from app.db.session import SessionLocal
from app.engine.datasets import resolve_dataset_ids
from app.engine.errors import EngineBusyError, EngineFailure
from app.engine.factory import get_engine_client
from app.engine.models import RetrievedChunk
from app.services.access import visible_document_ids
from app.services.engine_errors import DEGRADED_DATA, raise_engine_api_error

logger = logging.getLogger(__name__)

NO_EVIDENCE_ANSWER = "现有材料中没有相关依据。"
DEGRADED_ANSWER = "知识服务暂时不可用，本次无法基于材料作答。"
INTERRUPTED_SUFFIX = "\n\n（回答因知识服务异常中断）"
SYSTEM_PROMPT = (
    "你是项目知识库问答助手。只能依据检索到的项目材料回答；"
    "材料中没有依据时，只输出“现有材料中没有相关依据。”，禁止推测或编造。"
    "引用材料时用 [n] 标注来源。\n\n{knowledge}"
)
MAX_CITATIONS = 8
MAX_SNIPPET = 2000


@dataclass(frozen=True)
class CitationDraft:
    document_id: str
    content: str
    chunk_key: str
    offset_start: int | None = None
    offset_end: int | None = None
    page_no: int | None = None
    positions: list | None = None


def create_session(
    db: Session,
    *,
    project_id: int,
    user_id: int,
    title: str | None,
) -> ChatSession:
    session = ChatSession(
        project_id=project_id,
        user_id=user_id,
        title=(title or "").strip()[:100] or None,
    )
    db.add(session)
    db.commit()
    return session


def get_owned_session(db: Session, session_id: int, user_id: int) -> ChatSession:
    session = db.get(ChatSession, session_id)
    if session is None or session.user_id != user_id:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    return session


def session_payload(session: ChatSession) -> dict:
    return {
        "id": session.id,
        "project_id": session.project_id,
        "user_id": session.user_id,
        "title": session.title,
        "archived": session.archived,
        "created_at": session.created_at.isoformat() if session.created_at else None,
        "last_message_at": (
            session.last_message_at.isoformat() if session.last_message_at else None
        ),
    }


def start_turn(db: Session, session: ChatSession, content: str) -> tuple[ChatMessage, ChatMessage]:
    now = datetime.utcnow()
    user_message = ChatMessage(
        session_id=session.id,
        role=MessageRole.USER,
        content=content,
    )
    assistant_message = ChatMessage(
        session_id=session.id,
        role=MessageRole.ASSISTANT,
        content="",
        degraded=False,
    )
    db.add_all([user_message, assistant_message])
    if not session.title:
        session.title = content.strip()[:50]
    session.last_message_at = now
    db.commit()
    return user_message, assistant_message


def list_messages(
    db: Session,
    session: ChatSession,
    *,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    page = max(1, page)
    page_size = min(100, max(1, page_size))
    total = db.execute(
        select(func.count()).select_from(ChatMessage).where(ChatMessage.session_id == session.id)
    ).scalar_one()
    messages = list(
        db.execute(
            select(ChatMessage)
            .where(ChatMessage.session_id == session.id)
            .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars()
    )
    citations_by_message = _load_citations(db, [message.id for message in messages])
    material_ids = {
        citation.material_id
        for citations in citations_by_message.values()
        for citation in citations
    }
    titles = _material_titles(db, material_ids)
    items = [
        _message_payload(message, citations_by_message.get(message.id, []), titles)
        for message in messages
    ]
    return {"items": items, "page": page, "page_size": page_size, "total": total}


def stream_turn(
    session_id: int,
    assistant_message_id: int,
    question: str,
    *,
    user_id: int,
    roles: list[str],
) -> Iterator[str]:
    db = SessionLocal()
    session: ChatSession | None = None
    assistant: ChatMessage | None = None
    engine = None
    answer = ""
    engine_session_id: str | None = None
    finalized = False

    try:
        session = db.get(ChatSession, session_id)
        assistant = db.get(ChatMessage, assistant_message_id)
        if session is None or assistant is None:
            return

        yield _sse("meta", {"message_id": assistant.id, "session_id": session.id})

        # 授权事实源在平台 DB：先算文档级白名单，引擎只检索这些文档。
        dataset_ids = resolve_dataset_ids(db, session.project_id)
        document_ids = (
            visible_document_ids(
                db,
                project_id=session.project_id,
                roles=roles,
                user_id=user_id,
            )
            if dataset_ids
            else []
        )
        if not dataset_ids or not document_ids:
            _store_answer(
                db,
                session,
                assistant,
                NO_EVIDENCE_ANSWER,
                degraded=False,
                engine_session_id=None,
            )
            finalized = True
            yield _sse("delta", {"text": NO_EVIDENCE_ANSWER})
            yield _sse("done", {"degraded": False})
            return

        engine = get_engine_client(db=db, project_id=session.project_id)
        chunks = engine.retrieval(
            question,
            dataset_ids,
            document_ids=document_ids,
            page_size=MAX_CITATIONS,
            similarity_threshold=0.2,
        )
        retrieval_items = [_draft_from_chunk(chunk) for chunk in chunks]
        retrieval_items = _filter_drafts(
            db,
            session.project_id,
            retrieval_items,
            allowed_doc_ids=set(document_ids),
            roles=roles,
            user_id=user_id,
        )
        if not retrieval_items:
            _store_answer(
                db,
                session,
                assistant,
                NO_EVIDENCE_ANSWER,
                degraded=False,
                engine_session_id=None,
            )
            finalized = True
            yield _sse("delta", {"text": NO_EVIDENCE_ANSWER})
            yield _sse("done", {"degraded": False})
            return

        material_map = _material_map(
            db, session.project_id, {item.document_id for item in retrieval_items}
        )
        messages = _build_messages(db, session, assistant, retrieval_items, material_map)
        engine_session_id = session.engine_session_id
        for event in engine.stream_chat(messages=messages):
            if not isinstance(event, dict):
                continue
            event_session_id = event.get("session_id")
            if event_session_id:
                engine_session_id = str(event_session_id)
            piece = event.get("answer")
            if piece:
                text = str(piece)
                answer += text
                yield _sse("delta", {"text": text})

        answer = answer.strip()
        if not answer:
            raise ApiError(ErrorCode.UPSTREAM_ERROR, "知识服务未返回有效回答")

        citations = _persist_citations(db, assistant, retrieval_items, material_map)
        _store_answer(
            db,
            session,
            assistant,
            answer,
            degraded=False,
            engine_session_id=engine_session_id,
        )
        finalized = True

        for citation, material in citations:
            yield _sse("citation", _citation_payload(citation, material))
        yield _sse("done", {"degraded": False})
    except Exception as exc:
        api_error = _to_api_error(exc)
        if api_error.code == ErrorCode.INTERNAL_ERROR:
            logger.exception("chat stream failed session=%s", session_id)
        db.rollback()
        try:
            _store_degraded(
                db,
                session,
                assistant,
                partial=answer,
                engine_session_id=engine_session_id,
            )
        except Exception:
            logger.exception("failed to store degraded chat message session=%s", session_id)
            db.rollback()
        finalized = True
        yield _sse(
            "error",
            {"code": int(api_error.code), "message": api_error.message},
        )
    finally:
        if not finalized and assistant is not None:
            try:
                _store_degraded(
                    db,
                    session,
                    assistant,
                    partial=answer,
                    engine_session_id=engine_session_id,
                )
            except Exception:
                logger.exception("failed to finalize interrupted chat message=%s", assistant.id)
                db.rollback()
        if engine is not None and hasattr(engine, "close"):
            try:
                engine.close()
            except Exception:
                logger.exception("failed to close engine client session=%s", session_id)
        db.close()


def _to_api_error(exc: Exception) -> ApiError:
    if isinstance(exc, EngineBusyError):
        return ApiError(ErrorCode.UPSTREAM_UNAVAILABLE, data=DEGRADED_DATA)
    if isinstance(exc, EngineFailure):
        try:
            raise_engine_api_error(exc)
        except ApiError as mapped:
            return mapped
    if isinstance(exc, ApiError):
        return exc
    return ApiError(ErrorCode.INTERNAL_ERROR)


def _store_answer(
    db: Session,
    session: ChatSession | None,
    assistant: ChatMessage,
    content: str,
    *,
    degraded: bool,
    engine_session_id: str | None,
) -> None:
    assistant.content = content
    assistant.degraded = degraded
    if session is not None:
        if engine_session_id:
            session.engine_session_id = engine_session_id
        session.last_message_at = datetime.utcnow()
    db.commit()


def _store_degraded(
    db: Session,
    session: ChatSession | None,
    assistant: ChatMessage | None,
    *,
    partial: str,
    engine_session_id: str | None,
) -> None:
    if assistant is None:
        return
    content = partial.strip()
    assistant.content = f"{content}{INTERRUPTED_SUFFIX}" if content else DEGRADED_ANSWER
    assistant.degraded = True
    if session is not None:
        if engine_session_id:
            session.engine_session_id = engine_session_id
        session.last_message_at = datetime.utcnow()
    db.commit()


def _filter_drafts(
    db: Session,
    project_id: int,
    drafts: list[CitationDraft],
    *,
    allowed_doc_ids: set[str],
    roles: list[str],
    user_id: int,
) -> list[CitationDraft]:
    """二次校验：只保留白名单内、库内可查且当前用户可见的材料片段。"""
    if not drafts:
        return []
    material_map = _material_map(db, project_id, {item.document_id for item in drafts})
    policy = get_policy()
    filtered: list[CitationDraft] = []
    seen: set[tuple[str, str]] = set()
    for item in drafts:
        if item.document_id not in allowed_doc_ids:
            continue
        material = material_map.get(item.document_id)
        if material is None or not item.content.strip():
            continue
        if not policy.classification_visible(
            roles,
            material.classification.value,
            material.uploader_id == user_id,
        ):
            continue
        key = (item.document_id, item.chunk_key or item.content[:200])
        if key in seen:
            continue
        seen.add(key)
        filtered.append(item)
    return filtered[:MAX_CITATIONS]


def _build_messages(
    db: Session,
    session: ChatSession,
    assistant: ChatMessage,
    drafts: list[CitationDraft],
    material_map: dict[str, Material],
) -> list[dict[str, str]]:
    """自管上下文：只把通过二次校验的片段交给模型，引擎不再自行检索。"""
    blocks = []
    for index, draft in enumerate(drafts, start=1):
        material = material_map.get(draft.document_id)
        title = material.title if material is not None else "材料"
        blocks.append(f"[{index}] 《{title}》\n{draft.content.strip()[:1500]}")
    knowledge = "\n\n".join(blocks) or "（无）"
    history = _history_messages(db, session.id, assistant.id)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT.format(knowledge=knowledge)}
    ]
    messages.extend(history)
    return messages


def _history_messages(
    db: Session,
    session_id: int,
    before_message_id: int,
    *,
    limit: int = 10,
) -> list[dict[str, str]]:
    rows = list(
        db.execute(
            select(ChatMessage)
            .where(
                ChatMessage.session_id == session_id,
                ChatMessage.id < before_message_id,
                ChatMessage.content != "",
            )
            .order_by(ChatMessage.id.desc())
            .limit(limit)
        ).scalars()
    )
    return [
        {"role": message.role.value, "content": message.content}
        for message in reversed(rows)
    ]


def _material_map(
    db: Session,
    project_id: int,
    doc_ids: set[str] | list[str],
) -> dict[str, Material]:
    if not doc_ids:
        return {}
    rows = db.execute(
        select(Material)
        .where(
            Material.project_id == project_id,
            Material.ragflow_doc_id.in_(list(doc_ids)),
            Material.parse_status == ParseStatus.READY,
        )
        .order_by(Material.id.desc())
    ).scalars()
    mapping: dict[str, Material] = {}
    for material in rows:
        if material.ragflow_doc_id:
            mapping.setdefault(material.ragflow_doc_id, material)
    return mapping


def _persist_citations(
    db: Session,
    assistant: ChatMessage,
    drafts: list[CitationDraft],
    material_map: dict[str, Material],
) -> list[tuple[Citation, Material]]:
    counters: dict[str, int] = {}
    result: list[tuple[Citation, Material]] = []
    for draft in drafts:
        material = material_map.get(draft.document_id)
        if material is None:
            continue
        counters[draft.document_id] = counters.get(draft.document_id, 0) + 1
        citation = Citation(
            message_id=assistant.id,
            material_id=material.id,
            doc_id=draft.document_id,
            chunk_no=counters[draft.document_id],
            offset_start=draft.offset_start,
            offset_end=draft.offset_end,
            page_no=draft.page_no,
            positions=draft.positions,
            snippet=draft.content.strip()[:MAX_SNIPPET],
            verified=False,
        )
        db.add(citation)
        result.append((citation, material))
    return result


def _draft_from_chunk(chunk: RetrievedChunk) -> CitationDraft:
    positions = _positions(chunk.positions)
    return CitationDraft(
        document_id=chunk.document_id,
        content=chunk.content,
        chunk_key=chunk.chunk_id,
        page_no=_page_no(positions),
        positions=positions,
    )


def _positions(value: object) -> list | None:
    if not isinstance(value, list):
        return None
    positions = [item for item in value if isinstance(item, (list, tuple)) and len(item) == 5]
    return positions or None


def _page_no(positions: list | None) -> int | None:
    if not positions:
        return None
    first = positions[0]
    if not isinstance(first, (list, tuple)) or not first:
        return None
    try:
        return int(first[0])
    except (TypeError, ValueError):
        return None


def _load_citations(db: Session, message_ids: list[int]) -> dict[int, list[Citation]]:
    if not message_ids:
        return {}
    rows = db.execute(
        select(Citation)
        .where(Citation.message_id.in_(message_ids))
        .order_by(Citation.id.asc())
    ).scalars()
    grouped: dict[int, list[Citation]] = {}
    for row in rows:
        grouped.setdefault(row.message_id, []).append(row)
    return grouped


def _material_titles(db: Session, material_ids: set[int]) -> dict[int, str]:
    if not material_ids:
        return {}
    rows = db.execute(
        select(Material.id, Material.title).where(Material.id.in_(material_ids))
    )
    return {row.id: row.title for row in rows}


def _message_payload(
    message: ChatMessage,
    citations: list[Citation],
    titles: dict[int, str],
) -> dict:
    return {
        "id": message.id,
        "session_id": message.session_id,
        "role": message.role.value,
        "content": message.content,
        "degraded": message.degraded,
        "created_at": message.created_at.isoformat() if message.created_at else None,
        "citations": [
            {
                "material_id": citation.material_id,
                "material_title": titles.get(citation.material_id),
                "doc_id": citation.doc_id,
                "chunk_no": citation.chunk_no,
                "offset_start": citation.offset_start,
                "offset_end": citation.offset_end,
                "page_no": citation.page_no,
                "positions": citation.positions,
                "snippet": citation.snippet,
                "verified": citation.verified,
            }
            for citation in citations
        ],
    }


def _citation_payload(citation: Citation, material: Material) -> dict:
    return {
        "material_id": citation.material_id,
        "material_title": material.title,
        "doc_id": citation.doc_id,
        "chunk_no": citation.chunk_no,
        "offset_start": citation.offset_start,
        "offset_end": citation.offset_end,
        "page_no": citation.page_no,
        "positions": citation.positions,
        "snippet": citation.snippet,
        "verified": citation.verified,
    }


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"