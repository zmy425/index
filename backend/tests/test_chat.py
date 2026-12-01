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
    ChatMessage,
    ChatSession,
    Citation,
    DatasetMap,
    Material,
    Project,
    ProjectMember,
    User,
)
from app.db.session import SessionLocal
from app.engine.errors import EngineFailure
from app.engine.models import RetrievedChunk
from app.services.chat import DEGRADED_ANSWER, NO_EVIDENCE_ANSWER
from tests.conftest import auth_header, login


@dataclass
class FakeChatEngine:
    chunks: list[RetrievedChunk]
    answer: str = "根据材料 [1]，项目已完成需求梳理。"
    retrieval_failure: EngineFailure | None = None
    stream_failure: EngineFailure | None = None
    engine_session_id: str = "engine-session-1"

    def __post_init__(self) -> None:
        self.retrieval_calls: list[dict] = []
        self.stream_calls: list[dict] = []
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

    hidden = client.get(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=auth_header(teacher),
    )
    assert hidden.status_code == 404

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
    assert "需求说明" in messages[0]["content"]
    assert "项目已完成需求梳理" in messages[0]["content"]
    assert messages[-1] == {"role": "user", "content": "项目需求梳理到什么程度？"}

    citation_payload = next(data for name, data in events if name == "citation")
    assert citation_payload["material_id"] == chat_data["material_id"]
    assert citation_payload["material_title"] == "需求说明"
    assert citation_payload["doc_id"] == "doc-ready"
    assert citation_payload["chunk_no"] == 1
    assert citation_payload["page_no"] == 1
    assert citation_payload["positions"] == [[1, 10, 20, 30, 40]]
    assert citation_payload["verified"] is False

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
        assert citations[0].verified is False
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
    assert follow_messages[-1] == {"role": "user", "content": "需求基线包含哪些内容？"}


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
    assert dean_events[1][1]["text"] == NO_EVIDENCE_ANSWER
    assert dean_engine.stream_calls == []
    assert dean_engine.retrieval_calls[0]["document_ids"] == ["doc-ready"]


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