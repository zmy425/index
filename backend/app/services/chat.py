from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal
from app.core.audit import write_audit
from app.core.authz import get_policy
from app.core.config import get_settings
from app.core.errors import ApiError, ErrorCode
from app.core.time_utils import isoformat_cst
from app.db.enums import AuditResult, MessageRole, ParseStatus
from app.db.models import ChatMessage, ChatSession, Citation, Material, ProjectAssistant
from app.db.session import SessionLocal
from app.engine.errors import EngineBusyError, EngineFailure
from app.engine.factory import get_engine_client
from app.engine.models import RetrievedChunk
from app.services.engine_errors import DEGRADED_DATA, raise_engine_api_error
from app.services.projects import ensure_project_visible
from app.services.retrieval_scope import get_retrieval_scope

logger = logging.getLogger(__name__)

NO_EVIDENCE_ANSWER = "现有材料中没有相关依据。"
DEGRADED_ANSWER = "知识服务暂时不可用，本次无法基于材料作答。"
INTERRUPTED_SUFFIX = "\n\n（回答因知识服务异常中断）"
VERIFICATION_MISSING_SUFFIX = "\n\n（{count} 条引用未通过二次校验，已剔除，未纳入回答）"
SYSTEM_PROMPT = (
    "你是项目知识库问答助手。只能依据用户消息中【材料】的内容回答；"
    "材料中没有依据时，只输出“现有材料中没有相关依据。”，禁止推测或编造。"
    "引用材料时用 [n] 标注来源。"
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


@dataclass(frozen=True)
class AgentTurnResult:
    answer: str
    drafts: list[CitationDraft]
    material_map: dict[str, Material]
    engine_session_id: str | None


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


def _can_view_all(roles: list[str]) -> bool:
    # 院长暂不开放他人会话（"按需授权"尚无授权机制），避免受限材料内容经问答外泄。
    return "teacher" in roles


def get_visible_session(db: Session, principal: Principal, session_id: int) -> ChatSession:
    session = db.get(ChatSession, session_id)
    if session is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    ensure_project_visible(db, principal, session.project_id)
    if not _can_view_all(principal.roles) and session.user_id != principal.user.id:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    return session


def list_sessions(
    db: Session,
    principal: Principal,
    project_id: int,
    archived: bool | None = None,
) -> list[dict]:
    ensure_project_visible(db, principal, project_id)
    stmt = select(ChatSession).where(ChatSession.project_id == project_id)
    if archived is not None:
        stmt = stmt.where(ChatSession.archived == archived)
    if not _can_view_all(principal.roles):
        stmt = stmt.where(ChatSession.user_id == principal.user.id)
    stmt = stmt.order_by(
        ChatSession.last_message_at.is_(None),
        ChatSession.last_message_at.desc(),
        ChatSession.id.desc(),
    )
    return [session_payload(session) for session in db.execute(stmt).scalars()]


def archive_session(db: Session, principal: Principal, session_id: int) -> ChatSession:
    session = get_visible_session(db, principal, session_id)
    if session.user_id != principal.user.id:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    if not session.archived:
        session.archived = True
        db.commit()
    return session


def list_message_citations(db: Session, principal: Principal, message_id: int) -> list[dict]:
    message = db.get(ChatMessage, message_id)
    if message is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    get_visible_session(db, principal, message.session_id)
    rows = list(
        db.execute(
            select(Citation, Material)
            .join(Material, Material.id == Citation.material_id)
            .where(Citation.message_id == message.id)
            .order_by(Citation.id.asc())
        )
    )
    return [_citation_payload(citation, material) for citation, material in rows]


def session_payload(session: ChatSession) -> dict:
    return {
        "id": session.id,
        "project_id": session.project_id,
        "user_id": session.user_id,
        "title": session.title,
        "archived": session.archived,
        "created_at": isoformat_cst(session.created_at),
        "last_message_at": isoformat_cst(session.last_message_at),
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
        dataset_ids, document_ids = get_retrieval_scope(
            db,
            project_id=session.project_id,
            user_id=user_id,
            roles=roles,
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

        agent_id = _resolve_agent_id(db, session.project_id)
        if agent_id:
            # agent 在引擎内部检索+生成；平台只做生成后引用核验，核验前不向客户端吐任何内容。
            result = _run_agent_turn(
                db,
                engine,
                agent_id,
                project_id=session.project_id,
                question=question,
                dataset_ids=dataset_ids,
                document_ids=document_ids,
                session=session,
                user_id=user_id,
                roles=roles,
            )
            engine_session_id = result.engine_session_id or session.engine_session_id
            if not result.drafts:
                # 被拒/无证据时不保留本轮 agent 会话，避免下一轮沿用未授权上下文。
                session.engine_session_id = None
                _store_answer(
                    db,
                    session,
                    assistant,
                    result.answer,
                    degraded=False,
                    engine_session_id=None,
                )
                finalized = True
                yield _sse("delta", {"text": result.answer})
                yield _sse("done", {"degraded": False})
                return

            citations = _persist_citations(
                db, assistant, result.drafts, result.material_map
            )
            _store_answer(
                db,
                session,
                assistant,
                result.answer,
                degraded=False,
                engine_session_id=engine_session_id,
            )
            finalized = True
            yield _sse("delta", {"text": result.answer})
            for citation, material in citations:
                yield _sse("citation", _citation_payload(citation, material))
            yield _sse("done", {"degraded": False})
            return

        def retrieve() -> tuple[list[CitationDraft], int]:
            chunks = engine.retrieval(
                question,
                dataset_ids,
                document_ids=document_ids,
                page_size=MAX_CITATIONS,
                similarity_threshold=0.2,
            )
            drafts = [_draft_from_chunk(chunk) for chunk in chunks]
            return _filter_drafts(
                db,
                session.project_id,
                drafts,
                allowed_doc_ids=set(document_ids),
                roles=roles,
                user_id=user_id,
            )

        retrieval_items, rejected = retrieve()
        if rejected:
            # 契约：二次校验失败剔除后重答，最多 1 次；仍失败则保留可回答部分并说明缺失。
            retrieval_items, rejected = retrieve()
        if not retrieval_items:
            answer = NO_EVIDENCE_ANSWER + (
                VERIFICATION_MISSING_SUFFIX.format(count=rejected) if rejected else ""
            )
            _store_answer(
                db,
                session,
                assistant,
                answer,
                degraded=False,
                engine_session_id=None,
            )
            finalized = True
            yield _sse("delta", {"text": answer})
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
        if rejected:
            note = VERIFICATION_MISSING_SUFFIX.format(count=rejected)
            answer += note
            yield _sse("delta", {"text": note})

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


def _resolve_agent_id(db: Session, project_id: int) -> str | None:
    row = (
        db.execute(
            select(ProjectAssistant).where(ProjectAssistant.project_id == project_id)
        )
        .scalars()
        .first()
    )
    if row is not None and row.ragflow_agent_id:
        return row.ragflow_agent_id
    return get_settings().ragflow_agent_id or None


def _run_agent_turn(
    db: Session,
    engine,
    agent_id: str,
    *,
    project_id: int,
    question: str,
    dataset_ids: list[str],
    document_ids: list[str],
    session: ChatSession,
    user_id: int,
    roles: list[str],
) -> AgentTurnResult:
    """agent 生成后核验：引用越权则剔除命中的材料并整份重答一次，仍失败则拒答。"""
    settings = get_settings()
    material_map = _material_map(db, project_id, set(document_ids))
    allowed_materials = {str(material.id) for material in material_map.values()}
    if not allowed_materials:
        return AgentTurnResult(NO_EVIDENCE_ANSWER, [], {}, None)

    allowed_doc_ids = set(document_ids)
    for attempt in (0, 1):
        result = engine.agent_chat_completion(
            agent_id,
            question,
            stream=False,
            session_id=session.engine_session_id if attempt == 0 else None,
            inputs=_agent_inputs(dataset_ids, sorted(allowed_materials)),
            user_id=str(user_id),
            read_timeout=settings.ragflow_agent_timeout_read_seconds,
        )
        drafts = _agent_drafts(result.reference)
        kept, rejected = _partition_drafts(
            db,
            project_id,
            drafts,
            allowed_doc_ids=allowed_doc_ids,
            roles=roles,
            user_id=user_id,
        )
        if not rejected:
            answer = result.answer.strip()
            if not answer:
                raise ApiError(ErrorCode.UPSTREAM_ERROR, "知识服务未返回有效回答")
            engine_session_id = result.session_id or None
            if not kept:
                return AgentTurnResult(
                    NO_EVIDENCE_ANSWER, [], {}, engine_session_id
                )
            return AgentTurnResult(
                answer, kept[:MAX_CITATIONS], material_map, engine_session_id
            )

        offenders = _offending_material_ids(db, project_id, rejected)
        _audit_agent_rejection(
            db,
            session,
            user_id=user_id,
            attempt=attempt + 1,
            rejected=rejected,
            offenders=offenders,
        )
        suffix = VERIFICATION_MISSING_SUFFIX.format(count=len(rejected))
        if attempt == 1 or offenders is None:
            return AgentTurnResult(
                f"{NO_EVIDENCE_ANSWER}{suffix}",
                [],
                {},
                result.session_id or None,
            )
        # 白名单整体缩窄后再问一次；重试不带旧会话，避免模型沿用被拒答案。
        allowed_materials -= offenders
        allowed_doc_ids -= {
            item.document_id
            for item in rejected
            if item.document_id in allowed_doc_ids
        }
        if not allowed_materials:
            return AgentTurnResult(
                f"{NO_EVIDENCE_ANSWER}{suffix}",
                [],
                {},
                result.session_id or None,
            )

    raise ApiError(ErrorCode.INTERNAL_ERROR)


def _agent_inputs(dataset_ids: list[str], material_ids: list[str]) -> dict:
    # agent DSL 固定声明 ds1/ds2/ds3，少数据集时用合法 id 重复填充。
    ids = list(dataset_ids) or [""]
    padded = (ids * 3)[:3]
    inputs = {
        f"ds{index + 1}": {"value": value, "type": "line"}
        for index, value in enumerate(padded)
    }
    inputs["filter_value"] = {
        "value": json.dumps(material_ids, ensure_ascii=False),
        "type": "line",
    }
    return inputs


def _agent_drafts(reference: dict) -> list[CitationDraft]:
    chunks = reference.get("chunks") if isinstance(reference, dict) else None
    if not isinstance(chunks, list):
        return []
    drafts: list[CitationDraft] = []
    for item in chunks:
        if not isinstance(item, dict):
            continue
        positions = _positions(item.get("positions"))
        drafts.append(
            CitationDraft(
                document_id=str(item.get("document_id") or ""),
                content=str(item.get("content") or ""),
                chunk_key=str(item.get("chunk_id") or item.get("id") or ""),
                page_no=_page_no(positions),
                positions=positions,
            )
        )
    return drafts


def _offending_material_ids(
    db: Session, project_id: int, drafts: list[CitationDraft]
) -> set[str] | None:
    """把被拒引用映射回本项目材料；映射不到（如跨项目 doc）返回 None，只能拒答。"""
    mapping = _material_map(db, project_id, {item.document_id for item in drafts})
    material_ids: set[str] = set()
    for item in drafts:
        material = mapping.get(item.document_id)
        if material is None:
            return None
        material_ids.add(str(material.id))
    return material_ids


def _audit_agent_rejection(
    db: Session,
    session: ChatSession,
    *,
    user_id: int,
    attempt: int,
    rejected: list[CitationDraft],
    offenders: set[str] | None,
) -> None:
    write_audit(
        db,
        actor_id=user_id,
        action="chat.agent.verification_failed",
        result=AuditResult.FAILED,
        target_type="chat_session",
        target_id=str(session.id),
        scope=f"project:{session.project_id}",
        detail=json.dumps(
            {
                "attempt": attempt,
                "rejected_count": len(rejected),
                "rejected_docs": sorted({item.document_id for item in rejected}),
                "rejected_materials": sorted(offenders) if offenders is not None else None,
            },
            ensure_ascii=False,
        ),
    )
    logger.warning(
        "agent reference verification failed session=%s attempt=%s rejected=%s",
        session.id,
        attempt,
        len(rejected),
    )


def _filter_drafts(
    db: Session,
    project_id: int,
    drafts: list[CitationDraft],
    *,
    allowed_doc_ids: set[str],
    roles: list[str],
    user_id: int,
) -> tuple[list[CitationDraft], int]:
    """二次校验：只保留白名单内、库内可查且当前用户可见的材料片段。

    返回 (通过校验的片段, 校验失败条数)；重复片段不计入失败。
    """
    filtered, rejected = _partition_drafts(
        db, project_id, drafts, allowed_doc_ids=allowed_doc_ids, roles=roles, user_id=user_id
    )
    return filtered[:MAX_CITATIONS], len(rejected)


def _partition_drafts(
    db: Session,
    project_id: int,
    drafts: list[CitationDraft],
    *,
    allowed_doc_ids: set[str],
    roles: list[str],
    user_id: int,
) -> tuple[list[CitationDraft], list[CitationDraft]]:
    if not drafts:
        return [], []
    material_map = _material_map(db, project_id, {item.document_id for item in drafts})
    policy = get_policy()
    filtered: list[CitationDraft] = []
    rejected: list[CitationDraft] = []
    seen: set[tuple[str, str]] = set()
    for item in drafts:
        if item.document_id not in allowed_doc_ids:
            rejected.append(item)
            continue
        material = material_map.get(item.document_id)
        if material is None or not item.content.strip():
            rejected.append(item)
            continue
        if not policy.classification_visible(
            roles,
            material.classification.value,
            material.uploader_id == user_id,
        ):
            rejected.append(item)
            continue
        key = (item.document_id, item.chunk_key or item.content[:200])
        if key in seen:
            continue
        seen.add(key)
        filtered.append(item)
    return filtered, rejected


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
    if not history:
        return [{"role": "system", "content": SYSTEM_PROMPT}]
    question = history[-1]["content"]
    # RagFlow messages-only 不采用 system 内容，材料必须随当前用户消息注入。
    current = (
        f"【材料】\n{knowledge}\n\n"
        f"【问题】\n{question}\n\n"
        "请只依据【材料】回答；材料没有依据时只输出“现有材料中没有相关依据”。"
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(history[:-1])
    messages.append({"role": "user", "content": current})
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


class _TableTextParser(HTMLParser):
    """把切块里 HTML 化的表格还原成可读文本：行内单元格用 " | " 分隔，其余标签去掉。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._row_cells = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "tr":
            self._newline()
            self._row_cells = 0
        elif tag in ("td", "th"):
            if self._row_cells:
                self.parts.append(" | ")
            self._row_cells += 1
        elif tag in ("br", "p", "div", "li"):
            self._newline()

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("p", "div", "li", "tr", "table"):
            self._newline()

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def _newline(self) -> None:
        if self.parts and self.parts[-1] != "\n":
            self.parts.append("\n")


def _readable_snippet(text: str) -> str:
    """RagFlow 会把 Markdown 表格渲染成 HTML 再切块；引用片段展示前先转回纯文本。"""
    text = (text or "").strip()
    if not re.search(r"<table\b", text, re.IGNORECASE):
        return text
    parser = _TableTextParser()
    parser.feed(text)
    parser.close()
    lines: list[str] = []
    for raw in "".join(parser.parts).splitlines():
        line = re.sub(r"[ \t]+", " ", raw).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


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
            snippet=_readable_snippet(draft.content)[:MAX_SNIPPET],
            verified=True,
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
        "created_at": isoformat_cst(message.created_at),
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