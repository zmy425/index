from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import select

from app.db.enums import (
    Classification,
    MaterialType,
    ParseStatus,
    ProjectRole,
    ProjectStage,
    ProjectStatus,
)
from app.db.models import (
    AuditLog,
    ChatMessage,
    ChatSession,
    Citation,
    DatasetMap,
    Material,
    Project,
    ProjectAssistant,
    ProjectMember,
    User,
)
from app.db.session import SessionLocal
from app.engine.errors import EngineFailure
from app.engine.models import ChatResult, RetrievedChunk
from app.services.chat import (
    DEGRADED_ANSWER,
    NO_EVIDENCE_ANSWER,
    VERIFICATION_MISSING_SUFFIX,
    _readable_snippet,
)
from tests.conftest import auth_header, login


@dataclass
class FakeChatEngine:
    chunks: list[RetrievedChunk]
    answer: str = "根据材料 [1]，项目已完成需求梳理。"
    retrieval_failure: EngineFailure | None = None
    stream_failure: EngineFailure | None = None
    engine_session_id: str = "engine-session-1"
    retry_chunks: list[RetrievedChunk] | None = None
    agent_results: list[ChatResult] | None = None
    agent_failure: EngineFailure | None = None

    def __post_init__(self) -> None:
        self.retrieval_calls: list[dict] = []
        self.stream_calls: list[dict] = []
        self.agent_calls: list[dict] = []
        self.closed = False

    def retrieval(
        self,
        question: str,
        dataset_ids: list[str],
        *,
        document_ids=None,
        page=1,
        page_size=30,
        similarity_threshold=0.2,
    ):
        self.retrieval_calls.append(
            {
                "question": question,
                "dataset_ids": dataset_ids,
                "document_ids": document_ids,
                "page_size": page_size,
                "similarity_threshold": similarity_threshold,
            }
        )
        if self.retrieval_failure is not None:
            raise self.retrieval_failure
        if len(self.retrieval_calls) > 1 and self.retry_chunks is not None:
            return self.retry_chunks
        return self.chunks

    def stream_chat(self, *, messages=None, question=None, chat_id=None, session_id=None, **_kwargs):
        self.stream_calls.append(
            {"messages": messages, "question": question, "chat_id": chat_id, "session_id": session_id}
        )
        if self.stream_failure is not None:
            raise self.stream_failure
        mid = len(self.answer) // 2
        for piece in (self.answer[:mid], self.answer[mid:]):
            yield {"answer": piece}
        yield {
            "answer": "",
            "session_id": self.engine_session_id,
            "done": True,
        }

    def agent_chat_completion(
        self,
        agent_id,
        question,
        *,
        stream=False,
        session_id=None,
        inputs=None,
        user_id=None,
        return_trace=False,
        read_timeout=None,
    ):
        self.agent_calls.append(
            {
                "agent_id": agent_id,
                "question": question,
                "session_id": session_id,
                "inputs": inputs,
                "user_id": user_id,
                "read_timeout": read_timeout,
            }
        )
        if self.agent_failure is not None:
            raise self.agent_failure
        if self.agent_results:
            return self.agent_results.pop(0)
        return ChatResult(
            answer="",
            reference={},
            session_id=session_id or "",
            message_id="",
        )

    def close(self):
        self.closed = True


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        event = ""
        data = ""
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[len("event: ") :]
            elif line.startswith("data: "):
                data = line[len("data: ") :]
        events.append((event, json.loads(data)))
    return events


@pytest.fixture
def chat_data(client) -> dict[str, int]:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        student = db.execute(select(User).where(User.account == "student")).scalar_one()
        project = Project(
            name=f"W3 问答-{uuid.uuid4().hex[:8]}",
            description="chat",
            stage=ProjectStage.MATERIAL,
            status=ProjectStatus.ACTIVE,
            owner_id=teacher.id,
        )
        other = Project(
            name=f"W3 他人项目-{uuid.uuid4().hex[:8]}",
            description="chat-other",
            stage=ProjectStage.MATERIAL,
            status=ProjectStatus.ACTIVE,
            owner_id=teacher.id,
        )
        db.add_all([project, other])
        db.flush()
        db.add_all(
            [
                ProjectMember(
                    project_id=project.id,
                    user_id=teacher.id,
                    role_in_project=ProjectRole.TEACHER,
                ),
                ProjectMember(
                    project_id=project.id,
                    user_id=student.id,
                    role_in_project=ProjectRole.STUDENT,
                ),
            ]
        )
        for index, classification in enumerate(Classification):
            db.add(
                DatasetMap(
                    project_id=project.id,
                    classification=classification,
                    ragflow_dataset_id=f"ds-{project.id}-{index}",
                )
            )
        material = Material(
            project_id=project.id,
            type=MaterialType.REQUIREMENT,
            classification=Classification.PROJECT,
            title="需求说明",
            uploader_id=teacher.id,
            storage_key="w3/chat.md",
            filename="chat.md",
            size=5,
            parse_status=ParseStatus.READY,
            ragflow_doc_id="doc-ready",
            dataset_id=f"ds-{project.id}-1",
        )
        restricted = Material(
            project_id=project.id,
            type=MaterialType.PROCESS,
            classification=Classification.RESTRICTED,
            title="教师受限过程材料",
            uploader_id=teacher.id,
            storage_key="w3/restricted.md",
            filename="restricted.md",
            size=5,
            parse_status=ParseStatus.READY,
            ragflow_doc_id="doc-restricted",
            dataset_id=f"ds-{project.id}-2",
        )
        own_restricted = Material(
            project_id=project.id,
            type=MaterialType.PROCESS,
            classification=Classification.RESTRICTED,
            title="学生自己的受限过程材料",
            uploader_id=student.id,
            storage_key="w3/own-restricted.md",
            filename="own-restricted.md",
            size=5,
            parse_status=ParseStatus.READY,
            ragflow_doc_id="doc-own-restricted",
            dataset_id=f"ds-{project.id}-2",
        )
        db.add_all([material, restricted, own_restricted])
        db.commit()
        return {
            "project_id": project.id,
            "other_project_id": other.id,
            "material_id": material.id,
            "restricted_material_id": restricted.id,
            "own_restricted_material_id": own_restricted.id,
            "teacher_id": teacher.id,
            "student_id": student.id,
            "dataset_restricted": f"ds-{project.id}-2",
        }


def _patch_engine(monkeypatch, engine: FakeChatEngine) -> FakeChatEngine:
    monkeypatch.setattr("app.services.chat.get_engine_client", lambda **_: engine)
    return engine


def _chunk(
    document_id: str = "doc-ready",
    content: str = "项目已完成需求梳理，并形成需求基线。",
    position: list[int] | None = None,
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=f"chunk-{document_id}",
        document_id=document_id,
        document_name=f"{document_id}.md",
        content=content,
        similarity=0.87,
        positions=[position or [1, 10, 20, 30, 40]],
    )


def _create_session(client, token: str, project_id: int) -> int:
    response = client.post(
        f"/api/v1/projects/{project_id}/chat/sessions",
        headers=auth_header(token),
        json={},
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


def test_create_session_project_gate_and_ownership(client, chat_data) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")

    session_id = _create_session(client, student, chat_data["project_id"])
    assert session_id > 0

    outsider = client.post(
        f"/api/v1/projects/{chat_data['other_project_id']}/chat/sessions",
        headers=auth_header(student),
        json={},
    )
    assert outsider.status_code == 404
    assert outsider.json()["code"] == 40400

    visible = client.get(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(teacher),
    )
    assert visible.status_code == 200
    assert visible.json()["data"]["items"] == []

    dean = login(client, "dean")
    assert (
        client.post(
            f"/api/v1/projects/{chat_data['other_project_id']}/chat/sessions",
            headers=auth_header(dean),
            json={},
        ).status_code
        == 201
    )


def test_stream_answer_citations_and_follow_up(client, chat_data, monkeypatch) -> None:
    engine = _patch_engine(
        monkeypatch,
        FakeChatEngine(chunks=[_chunk()]),
    )
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "项目需求梳理到什么程度？"},
    )
    assert response.status_code == 200
    events = _parse_sse(response.text)
    names = [name for name, _ in events]
    assert names[0] == "meta"
    assert names[-1] == "done"
    assert names.count("delta") == 2
    assert "citation" in names
    assert names.index("citation") < names.index("done")

    meta = events[0][1]
    assert meta["session_id"] == session_id
    assert engine.retrieval_calls[0]["page_size"] == 8
    assert set(engine.retrieval_calls[0]["dataset_ids"]) == {
        f"ds-{chat_data['project_id']}-0",
        f"ds-{chat_data['project_id']}-1",
        f"ds-{chat_data['project_id']}-2",
    }
    assert set(engine.retrieval_calls[0]["document_ids"]) == {
        "doc-ready",
        "doc-own-restricted",
    }

    messages = engine.stream_calls[0]["messages"]
    assert messages[0]["role"] == "system"
    assert "需求说明" not in messages[0]["content"]
    assert messages[-1]["role"] == "user"
    assert "需求说明" in messages[-1]["content"]
    assert "项目已完成需求梳理" in messages[-1]["content"]
    assert "项目需求梳理到什么程度？" in messages[-1]["content"]

    citation_payload = next(data for name, data in events if name == "citation")
    assert citation_payload["material_id"] == chat_data["material_id"]
    assert citation_payload["material_title"] == "需求说明"
    assert citation_payload["doc_id"] == "doc-ready"
    assert citation_payload["chunk_no"] == 1
    assert citation_payload["page_no"] == 1
    assert citation_payload["positions"] == [[1, 10, 20, 30, 40]]
    assert citation_payload["verified"] is True

    with SessionLocal() as db:
        session = db.get(ChatSession, session_id)
        assert session.engine_session_id == engine.engine_session_id
        assistant = (
            db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant")
                .order_by(ChatMessage.id.desc())
            )
            .scalars()
            .first()
        )
        assert assistant.content == engine.answer
        assert assistant.degraded is False
        citations = list(
            db.execute(select(Citation).where(Citation.message_id == assistant.id)).scalars()
        )
        assert len(citations) == 1
        assert citations[0].verified is True
        assert citations[0].page_no == 1
        assert citations[0].positions == [[1, 10, 20, 30, 40]]
        assert citations[0].snippet.startswith("项目已完成需求梳理")

    history = client.get(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
    )
    assert history.status_code == 200
    items = history.json()["data"]["items"]
    assert [item["role"] for item in items] == ["user", "assistant"]
    assert items[1]["content"] == engine.answer
    assert items[1]["citations"][0]["material_title"] == "需求说明"
    assert items[1]["citations"][0]["page_no"] == 1
    assert items[1]["citations"][0]["positions"] == [[1, 10, 20, 30, 40]]

    follow_up = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "需求基线包含哪些内容？"},
    )
    assert follow_up.status_code == 200
    follow_messages = engine.stream_calls[1]["messages"]
    assert {"role": "user", "content": "项目需求梳理到什么程度？"} in follow_messages
    assert {"role": "assistant", "content": engine.answer} in follow_messages
    assert follow_messages[-1]["role"] == "user"
    assert "需求基线包含哪些内容？" in follow_messages[-1]["content"]
    assert "【材料】" in follow_messages[-1]["content"]

    with SessionLocal() as db:
        audit = (
            db.execute(
                select(AuditLog).where(
                    AuditLog.action == "chat.ask",
                    AuditLog.target_id == str(session_id),
                )
            )
            .scalars()
            .first()
        )
        assert audit is not None


def test_restricted_chunks_filtered_by_role_and_ownership(
    client, chat_data, monkeypatch
) -> None:
    chunks = [
        _chunk("doc-restricted", "教师上传的受限过程记录。"),
        _chunk("doc-own-restricted", "学生自己上传的受限草稿。"),
    ]

    student_engine = _patch_engine(monkeypatch, FakeChatEngine(chunks=list(chunks)))
    student = login(client, "student")
    student_session = _create_session(client, student, chat_data["project_id"])
    student_response = client.post(
        f"/api/v1/chat/sessions/{student_session}/messages",
        headers=auth_header(student),
        json={"content": "受限材料里写了什么？"},
    )
    student_events = _parse_sse(student_response.text)
    student_citations = [data for name, data in student_events if name == "citation"]
    assert [item["material_id"] for item in student_citations] == [
        chat_data["own_restricted_material_id"]
    ]
    assert set(student_engine.retrieval_calls[0]["document_ids"]) == {
        "doc-ready",
        "doc-own-restricted",
    }

    teacher_engine = _patch_engine(monkeypatch, FakeChatEngine(chunks=list(chunks)))
    teacher = login(client, "teacher")
    teacher_session = _create_session(client, teacher, chat_data["project_id"])
    teacher_response = client.post(
        f"/api/v1/chat/sessions/{teacher_session}/messages",
        headers=auth_header(teacher),
        json={"content": "受限材料里写了什么？"},
    )
    teacher_events = _parse_sse(teacher_response.text)
    teacher_citations = [data for name, data in teacher_events if name == "citation"]
    assert {item["doc_id"] for item in teacher_citations} == {
        "doc-restricted",
        "doc-own-restricted",
    }
    assert set(teacher_engine.retrieval_calls[0]["document_ids"]) == {
        "doc-ready",
        "doc-restricted",
        "doc-own-restricted",
    }

    dean_engine = _patch_engine(monkeypatch, FakeChatEngine(chunks=list(chunks)))
    dean = login(client, "dean")
    dean_session = _create_session(client, dean, chat_data["project_id"])
    dean_response = client.post(
        f"/api/v1/chat/sessions/{dean_session}/messages",
        headers=auth_header(dean),
        json={"content": "受限材料里写了什么？"},
    )
    dean_events = _parse_sse(dean_response.text)
    assert [name for name, _ in dean_events] == ["meta", "delta", "done"]
    assert dean_events[1][1]["text"] == (
        NO_EVIDENCE_ANSWER + "\n\n（2 条引用未通过二次校验，已剔除，未纳入回答）"
    )
    assert dean_engine.stream_calls == []
    assert dean_engine.retrieval_calls[0]["document_ids"] == ["doc-ready"]
    # 首次检索全被剔除，按契约重答一次
    assert len(dean_engine.retrieval_calls) == 2


def test_stream_without_retrieval_returns_fixed_phrase(client, chat_data, monkeypatch) -> None:
    engine = _patch_engine(monkeypatch, FakeChatEngine(chunks=[]))
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "项目预算是多少？"},
    )
    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == ["meta", "delta", "done"]
    assert events[1][1]["text"] == NO_EVIDENCE_ANSWER
    assert events[2][1]["degraded"] is False
    assert engine.stream_calls == []

    with SessionLocal() as db:
        assistant = (
            db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant")
                .order_by(ChatMessage.id.desc())
            )
            .scalars()
            .first()
        )
        assert assistant.content == NO_EVIDENCE_ANSWER
        assert (
            db.execute(select(Citation).where(Citation.message_id == assistant.id)).first()
            is None
        )


def test_empty_document_whitelist_skips_retrieval(client, chat_data, monkeypatch) -> None:
    engine = _patch_engine(monkeypatch, FakeChatEngine(chunks=[_chunk()]))
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    with SessionLocal() as db:
        materials = db.execute(
            select(Material).where(
                Material.project_id == chat_data["project_id"],
                Material.ragflow_doc_id.in_(["doc-ready", "doc-own-restricted"]),
            )
        ).scalars()
        for material in materials:
            material.parse_status = ParseStatus.FAILED
        db.commit()

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "项目预算是多少？"},
    )
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == ["meta", "delta", "done"]
    assert events[1][1]["text"] == NO_EVIDENCE_ANSWER
    assert engine.retrieval_calls == []
    assert engine.stream_calls == []


def test_stream_engine_failure_degrades_without_fabrication(
    client, chat_data, monkeypatch
) -> None:
    engine = _patch_engine(
        monkeypatch,
        FakeChatEngine(
            chunks=[_chunk()],
            retrieval_failure=EngineFailure(code=105, message="connection error"),
        ),
    )
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "项目进度如何？"},
    )
    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == ["meta", "error"]
    assert events[1][1]["code"] == 50301
    assert engine.stream_calls == []

    with SessionLocal() as db:
        assistant = (
            db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant")
                .order_by(ChatMessage.id.desc())
            )
            .scalars()
            .first()
        )
        assert assistant.degraded is True
        assert assistant.content == DEGRADED_ANSWER
        assert (
            db.execute(select(Citation).where(Citation.message_id == assistant.id)).first()
            is None
        )


def test_stream_persists_partial_answer_on_upstream_failure(
    client, chat_data, monkeypatch
) -> None:
    class PartialFailureEngine(FakeChatEngine):
        def stream_chat(self, **kwargs):
            yield {"answer": "根据材料，"}
            raise EngineFailure(code=105, message="stream broken")

    _patch_engine(monkeypatch, PartialFailureEngine(chunks=[_chunk()]))
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "项目进度如何？"},
    )
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == ["meta", "delta", "error"]
    with SessionLocal() as db:
        assistant = (
            db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant")
                .order_by(ChatMessage.id.desc())
            )
            .scalars()
            .first()
        )
        assert assistant.degraded is True
        assert "根据材料，" in assistant.content
        assert "知识服务异常中断" in assistant.content


def test_retry_after_rejected_chunks_succeeds(client, chat_data, monkeypatch) -> None:
    engine = _patch_engine(
        monkeypatch,
        FakeChatEngine(
            chunks=[_chunk("doc-restricted", "教师上传的受限过程记录。")],
            retry_chunks=[_chunk()],
        ),
    )
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "需求梳理进度？"},
    )
    events = _parse_sse(response.text)
    assert len(engine.retrieval_calls) == 2
    assert [name for name, _ in events] == ["meta", "delta", "delta", "citation", "done"]
    assert "二次校验" not in "".join(data["text"] for name, data in events if name == "delta")

    citations = [data for name, data in events if name == "citation"]
    assert [item["doc_id"] for item in citations] == ["doc-ready"]
    assert citations[0]["verified"] is True

    with SessionLocal() as db:
        assistant = (
            db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant")
                .order_by(ChatMessage.id.desc())
            )
            .scalars()
            .first()
        )
        assert assistant.content == engine.answer


def test_rejected_chunks_after_retry_append_missing_note(client, chat_data, monkeypatch) -> None:
    engine = _patch_engine(
        monkeypatch,
        FakeChatEngine(
            chunks=[_chunk(), _chunk("doc-restricted", "教师上传的受限过程记录。")]
        ),
    )
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "需求梳理进度？"},
    )
    events = _parse_sse(response.text)
    assert len(engine.retrieval_calls) == 2
    assert [name for name, _ in events] == [
        "meta",
        "delta",
        "delta",
        "delta",
        "citation",
        "done",
    ]
    note = events[3][1]["text"]
    assert "1 条引用未通过二次校验" in note

    with SessionLocal() as db:
        assistant = (
            db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant")
                .order_by(ChatMessage.id.desc())
            )
            .scalars()
            .first()
        )
        assert assistant.content == engine.answer + note
        stored = list(
            db.execute(select(Citation).where(Citation.message_id == assistant.id)).scalars()
        )
        assert [row.doc_id for row in stored] == ["doc-ready"]
        assert stored[0].verified is True


def test_message_citations_endpoint_visibility(client, chat_data, monkeypatch) -> None:
    _patch_engine(monkeypatch, FakeChatEngine(chunks=[_chunk()]))
    student = login(client, "student")
    teacher = login(client, "teacher")
    dean = login(client, "dean")
    session_id = _create_session(client, student, chat_data["project_id"])

    sent = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "需求基线是什么？"},
    )
    events = _parse_sse(sent.text)
    message_id = events[0][1]["message_id"]

    own = client.get(
        f"/api/v1/messages/{message_id}/citations", headers=auth_header(student)
    )
    assert own.status_code == 200, own.text
    items = own.json()["data"]
    assert len(items) == 1
    assert items[0]["material_id"] == chat_data["material_id"]
    assert items[0]["verified"] is True

    assert (
        client.get(
            f"/api/v1/messages/{message_id}/citations", headers=auth_header(teacher)
        ).status_code
        == 200
    )
    hidden = client.get(
        f"/api/v1/messages/{message_id}/citations", headers=auth_header(dean)
    )
    assert hidden.status_code == 404
    assert hidden.json()["code"] == 40400
    missing = client.get("/api/v1/messages/999999/citations", headers=auth_header(student))
    assert missing.status_code == 404


def test_archived_session_rejects_new_question(client, chat_data, monkeypatch) -> None:
    _patch_engine(monkeypatch, FakeChatEngine(chunks=[_chunk()]))
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    with SessionLocal() as db:
        session = db.get(ChatSession, session_id)
        session.archived = True
        db.commit()

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "还能问吗？"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == 40901


def test_chat_requires_authentication(client, chat_data) -> None:
    response = client.post(
        f"/api/v1/projects/{chat_data['project_id']}/chat/sessions",
        json={},
    )
    assert response.status_code == 401
    assert response.json()["code"] == 40100


def _enable_agent(project_id: int, agent_id: str = "agent-project") -> None:
    with SessionLocal() as db:
        db.add(ProjectAssistant(project_id=project_id, ragflow_agent_id=agent_id))
        db.commit()


def _agent_chunk(document_id: str, content: str = "材料内容。") -> dict:
    return {
        "chunk_id": f"chunk-{document_id}",
        "document_id": document_id,
        "content": content,
        "positions": [[1, 10, 20, 30, 40]],
    }


def _agent_result(chunks: list[dict], answer: str = "根据材料 [1]，已完成。") -> ChatResult:
    return ChatResult(
        answer=answer,
        reference={"chunks": chunks, "total": len(chunks)},
        session_id="agent-session-1",
        message_id="agent-message-1",
    )


def _filter_ids(call: dict) -> set[str]:
    return set(json.loads(call["inputs"]["filter_value"]["value"]))


def test_agent_answer_verified_before_streaming(client, chat_data, monkeypatch) -> None:
    _enable_agent(chat_data["project_id"])
    engine = _patch_engine(
        monkeypatch,
        FakeChatEngine(
            chunks=[],
            agent_results=[
                _agent_result([_agent_chunk("doc-ready")], "根据材料 [1]，需求已梳理。"),
                _agent_result([_agent_chunk("doc-ready")], "后续回答。"),
            ],
        ),
    )
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "项目需求梳理到什么程度？"},
    )
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == ["meta", "delta", "citation", "done"]
    assert events[1][1]["text"] == "根据材料 [1]，需求已梳理。"
    assert events[2][1]["material_id"] == chat_data["material_id"]
    assert events[2][1]["verified"] is True
    assert engine.retrieval_calls == []
    assert engine.stream_calls == []

    assert len(engine.agent_calls) == 1
    call = engine.agent_calls[0]
    assert call["agent_id"] == "agent-project"
    assert call["session_id"] is None
    assert call["read_timeout"] and call["read_timeout"] > 0
    assert {
        call["inputs"]["ds1"]["value"],
        call["inputs"]["ds2"]["value"],
        call["inputs"]["ds3"]["value"],
    } == {
        f"ds-{chat_data['project_id']}-0",
        f"ds-{chat_data['project_id']}-1",
        f"ds-{chat_data['project_id']}-2",
    }
    assert _filter_ids(call) == {
        str(chat_data["material_id"]),
        str(chat_data["own_restricted_material_id"]),
    }

    with SessionLocal() as db:
        session = db.get(ChatSession, session_id)
        assert session.engine_session_id == "agent-session-1"
        assistant = (
            db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant")
                .order_by(ChatMessage.id.desc())
            )
            .scalars()
            .first()
        )
        assert assistant.content == "根据材料 [1]，需求已梳理。"
        assert assistant.degraded is False

    follow_up = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "需求基线包含哪些内容？"},
    )
    assert follow_up.status_code == 200
    assert engine.agent_calls[1]["session_id"] == "agent-session-1"


def test_agent_rejected_reference_retries_with_narrowed_whitelist(
    client, chat_data, monkeypatch
) -> None:
    _enable_agent(chat_data["project_id"])
    engine = _patch_engine(
        monkeypatch,
        FakeChatEngine(
            chunks=[],
            agent_results=[
                _agent_result(
                    [
                        _agent_chunk("doc-restricted", "教师上传的受限过程记录。"),
                        _agent_chunk("doc-ready"),
                    ],
                    "含受限内容的答案",
                ),
                _agent_result([_agent_chunk("doc-ready")], "重答后的合规答案。"),
            ],
        ),
    )
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "需求梳理进度？"},
    )
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == ["meta", "delta", "citation", "done"]
    assert events[1][1]["text"] == "重答后的合规答案。"
    assert events[2][1]["doc_id"] == "doc-ready"

    assert len(engine.agent_calls) == 2
    assert engine.agent_calls[1]["session_id"] is None
    assert str(chat_data["restricted_material_id"]) not in _filter_ids(engine.agent_calls[1])

    with SessionLocal() as db:
        audit = (
            db.execute(
                select(AuditLog).where(
                    AuditLog.action == "chat.agent.verification_failed",
                    AuditLog.target_id == str(session_id),
                )
            )
            .scalars()
            .first()
        )
        assert audit is not None
        assert audit.result.value == "failed"
        assert "doc-restricted" in (audit.detail or "")
        assistant = (
            db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant")
                .order_by(ChatMessage.id.desc())
            )
            .scalars()
            .first()
        )
        assert assistant.content == "重答后的合规答案。"


def test_agent_second_rejection_refuses_instead_of_leaking(
    client, chat_data, monkeypatch
) -> None:
    _enable_agent(chat_data["project_id"])
    restricted = _agent_result(
        [_agent_chunk("doc-restricted", "教师上传的受限过程记录。")],
        "越权答案",
    )
    engine = _patch_engine(
        monkeypatch,
        FakeChatEngine(chunks=[], agent_results=[restricted, restricted]),
    )
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "受限材料写了什么？"},
    )
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == ["meta", "delta", "done"]
    expected = NO_EVIDENCE_ANSWER + VERIFICATION_MISSING_SUFFIX.format(count=1)
    assert events[1][1]["text"] == expected
    assert len(engine.agent_calls) == 2

    with SessionLocal() as db:
        session = db.get(ChatSession, session_id)
        assert session.engine_session_id is None
        assistant = (
            db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant")
                .order_by(ChatMessage.id.desc())
            )
            .scalars()
            .first()
        )
        assert assistant.content == expected
        assert (
            db.execute(select(Citation).where(Citation.message_id == assistant.id)).first()
            is None
        )


def test_agent_answer_without_reference_is_refused(client, chat_data, monkeypatch) -> None:
    _enable_agent(chat_data["project_id"])
    engine = _patch_engine(
        monkeypatch,
        FakeChatEngine(
            chunks=[],
            agent_results=[
                ChatResult(
                    answer="没有依据的推测。",
                    reference={"chunks": [], "total": 0},
                    session_id="agent-session-x",
                    message_id="m",
                )
            ],
        ),
    )
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "项目预算是多少？"},
    )
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == ["meta", "delta", "done"]
    assert events[1][1]["text"] == NO_EVIDENCE_ANSWER
    assert len(engine.agent_calls) == 1


def test_agent_failure_degrades_without_fabrication(client, chat_data, monkeypatch) -> None:
    _enable_agent(chat_data["project_id"])
    _patch_engine(
        monkeypatch,
        FakeChatEngine(
            chunks=[],
            agent_failure=EngineFailure(code=105, message="agent broken"),
        ),
    )
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    response = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "项目进度如何？"},
    )
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == ["meta", "error"]
    with SessionLocal() as db:
        assistant = (
            db.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id, ChatMessage.role == "assistant")
                .order_by(ChatMessage.id.desc())
            )
            .scalars()
            .first()
        )
        assert assistant.degraded is True
        assert assistant.content == DEGRADED_ANSWER


def _list_sessions(client, token: str, project_id: int, **params) -> list[dict]:
    response = client.get(
        f"/api/v1/projects/{project_id}/chat/sessions",
        headers=auth_header(token),
        params=params,
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_session_list_visibility_per_role(client, chat_data) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")

    student_session = _create_session(client, student, chat_data["project_id"])
    teacher_session = _create_session(client, teacher, chat_data["project_id"])
    dean_session = _create_session(client, dean, chat_data["project_id"])

    assert {row["id"] for row in _list_sessions(client, student, chat_data["project_id"])} == {
        student_session
    }
    assert {row["id"] for row in _list_sessions(client, teacher, chat_data["project_id"])} == {
        student_session,
        teacher_session,
        dean_session,
    }
    # 院长按需授权暂未开放，只看到本人会话
    assert {row["id"] for row in _list_sessions(client, dean, chat_data["project_id"])} == {
        dean_session
    }

    student_other = client.get(
        f"/api/v1/projects/{chat_data['other_project_id']}/chat/sessions",
        headers=auth_header(student),
    )
    assert student_other.status_code == 404
    assert student_other.json()["code"] == 40400

    hidden_messages = client.get(
        f"/api/v1/chat/sessions/{student_session}/messages",
        headers=auth_header(dean),
    )
    assert hidden_messages.status_code == 404


def test_teacher_can_read_but_not_post_to_student_session(
    client, chat_data, monkeypatch
) -> None:
    _patch_engine(monkeypatch, FakeChatEngine(chunks=[_chunk()]))
    teacher = login(client, "teacher")
    student = login(client, "student")
    session_id = _create_session(client, student, chat_data["project_id"])

    sent = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(student),
        json={"content": "需求基线是什么？"},
    )
    assert sent.status_code == 200

    read = client.get(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(teacher),
    )
    assert read.status_code == 200, read.text
    assert read.json()["data"]["total"] == 2

    teacher_post = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(teacher),
        json={"content": "教师插话"},
    )
    assert teacher_post.status_code == 404


def test_archive_session_owner_only_and_filtered_list(client, chat_data) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")
    session_id = _create_session(client, student, chat_data["project_id"])

    for token in (teacher, dean):
        denied = client.post(
            f"/api/v1/chat/sessions/{session_id}/archive", headers=auth_header(token)
        )
        assert denied.status_code == 404
        assert denied.json()["code"] == 40400

    archived = client.post(
        f"/api/v1/chat/sessions/{session_id}/archive", headers=auth_header(student)
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["data"]["archived"] is True

    again = client.post(
        f"/api/v1/chat/sessions/{session_id}/archive", headers=auth_header(student)
    )
    assert again.status_code == 200
    assert again.json()["data"]["archived"] is True

    assert _list_sessions(client, student, chat_data["project_id"], archived="false") == []
    active = _list_sessions(client, student, chat_data["project_id"], archived="true")
    assert [row["id"] for row in active] == [session_id]

    teacher_archived = _list_sessions(
        client, teacher, chat_data["project_id"], archived="true"
    )
    assert session_id in {row["id"] for row in teacher_archived}

def test_readable_snippet_converts_html_tables():
    raw = (
        "### 1.4 已有数据模型\n"
        "<table>\n"
        "<tr><th>文件</th><th>模型</th></tr>\n"
        "<tr><td>app/db/models/project.py</td><td>Project &amp; Milestone</td></tr>\n"
        "</table>\n"
        "表格之后还有正文。"
    )
    converted = _readable_snippet(raw)
    assert "<table" not in converted and "<td" not in converted
    assert "文件 | 模型" in converted
    assert "app/db/models/project.py | Project & Milestone" in converted
    assert converted.startswith("### 1.4 已有数据模型")
    assert converted.endswith("表格之后还有正文。")
    assert "\n\n" not in converted


def test_readable_snippet_leaves_plain_text_untouched():
    text = "| 文件 | 模型 |\n|---|---|\n| a.py | Project |"
    assert _readable_snippet(text) == text
    assert _readable_snippet("比较 a < b 时不要误伤") == "比较 a < b 时不要误伤"
