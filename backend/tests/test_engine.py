from __future__ import annotations

import json

import httpx

from app.db.enums import ParseStatus
from app.engine.client import RagFlowClient, _normalize_chat_events
from app.engine.errors import EngineFailure, classify
from app.engine.mock import MockRagFlowClient
from app.engine.models import parse_status_from_engine


def test_classify_matches_observed_v1_behavior() -> None:
    assert classify(401, 401, "Invalid access token") == "auth"
    assert classify(200, 109, "email and password do not match") == "auth"
    assert classify(200, 403, "Permission denied") == "permission"
    assert classify(200, 108, "lacks permission for datasets") == "permission"
    assert classify(200, 106, "operation still running") == "running"
    assert classify(200, 102, "ingestion task is RUNNING; wait for a terminal state") == "running"
    assert classify(504, None, "timeout") == "timeout"
    assert classify(500, None, "server error") == "upstream"


def test_failure_platform_mapping() -> None:
    assert EngineFailure(code=109, message="bad token").platform_code.name == "UPSTREAM_AUTH_ERROR"
    assert EngineFailure(code=403, message="denied").platform_code.name == "UPSTREAM_PERMISSION_ERROR"
    assert EngineFailure(code=500, message="boom").platform_code.name == "UPSTREAM_ERROR"


def test_parse_status_mapping() -> None:
    assert parse_status_from_engine("UNSTART") == ParseStatus.UPLOADED
    assert parse_status_from_engine("SCHEDULE") == ParseStatus.PARSING
    assert parse_status_from_engine("RUNNING") == ParseStatus.PARSING
    assert parse_status_from_engine("COMPLETED") == ParseStatus.READY
    assert parse_status_from_engine("DONE") == ParseStatus.READY
    assert parse_status_from_engine("FAILED") == ParseStatus.FAILED
    assert parse_status_from_engine("3") == ParseStatus.READY
    assert parse_status_from_engine("unknown") == ParseStatus.UPLOADED


def test_chat_stream_drops_thinking_and_final_echo() -> None:
    events = [
        {"answer": "<think>", "start_to_think": True},
        {"answer": "internal reasoning"},
        {"answer": "</think>", "end_to_think": True},
        {"answer": "答"},
        {"answer": "案"},
        {"answer": "案", "final": True},
        True,
    ]
    output = list(_normalize_chat_events(iter(events)))
    assert "".join(event.get("answer") or "" for event in output) == "答案"
    assert output[-1]["final"] is True


def test_chat_stream_drops_final_full_answer_echo() -> None:
    events = [
        {"answer": "答"},
        {"answer": "案"},
        {"answer": "答案", "final": True},
    ]
    output = list(_normalize_chat_events(iter(events)))
    assert "".join(event.get("answer") or "" for event in output) == "答案"
    assert output[-1]["final"] is True


def test_chat_stream_strips_complete_inline_think_block() -> None:
    events = [
        {"answer": "<think>hidden</think>可见"},
        {"answer": "可见", "final": True},
    ]
    output = list(_normalize_chat_events(iter(events)))
    assert "".join(event.get("answer") or "" for event in output) == "可见"


def test_mock_engine_roundtrip() -> None:
    client = MockRagFlowClient()
    dataset = client.create_dataset("kb_test")
    document = client.upload_document(dataset.id, "sample.md", b"Owner: Teacher Zhang")
    assert document.status == ParseStatus.UPLOADED

    client.parse_documents(dataset.id, [document.id])
    ready = client.get_document(dataset.id, document.id)
    assert ready is not None
    assert ready.status == ParseStatus.READY

    chunks = client.retrieval("owner", [dataset.id])
    assert chunks and chunks[0].document_name == "sample.md"

    answer = client.chat_completion(question="who is the owner?")
    assert "existing materials" in answer.answer or "现有材料" in answer.answer

    client.delete_datasets([dataset.id])
    assert client.list_datasets() == []


def test_agent_chat_completion_unwraps_nested_payload() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "session_id": "s1",
                    "message_id": "m1",
                    "data": {
                        "content": "答案",
                        "reference": {"chunks": [{"document_id": "d1"}], "total": 1},
                    },
                },
            },
        )

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = RagFlowClient("http://engine.local", "test-key", http_client=http)
    result = client.agent_chat_completion(
        "a1",
        "问题",
        inputs={"filter_value": {"value": '["1"]', "type": "line"}},
        user_id="7",
        read_timeout=5,
    )
    http.close()

    assert result.answer == "答案"
    assert result.reference["chunks"][0]["document_id"] == "d1"
    assert result.session_id == "s1"
    assert result.message_id == "m1"
    assert captured["body"]["agent_id"] == "a1"
    assert captured["body"]["inputs"]["filter_value"]["value"] == '["1"]'


def test_mock_chat_assistant_returns_citation() -> None:
    client = MockRagFlowClient()
    dataset = client.create_dataset("kb_chat_test")
    document = client.upload_document(dataset.id, "sample.md", b"Owner: Teacher Zhang")
    client.parse_documents(dataset.id, [document.id])
    chat_id = client.create_chat("assistant", [dataset.id], prompt_config={"quote": True})

    result = client.chat_completion(
        chat_id=chat_id,
        messages=[{"role": "user", "content": "who is the owner?"}],
        stream=False,
    )
    assert result.answer
    assert result.reference["chunks"]
    assert result.reference["chunks"][0]["document_keyword"] == "sample.md"

    client.delete_chats([chat_id])
    assert client.chats == {}
