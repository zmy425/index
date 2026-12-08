from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from typing import Any

from app.db.enums import ParseStatus
from app.engine.models import (
    ChatResult,
    DatasetInfo,
    DocumentInfo,
    EngineHealth,
    RetrievedChunk,
)


class MockRagFlowClient:
    """本地 mock 引擎：让前端与后端在 RagFlow 未就绪时零等待开发。

    行为与 RagFlowClient 的方法签名保持一致；解析立即完成，检索为简单关键词匹配。
    """

    def __init__(self, *_: object, **__: object) -> None:
        self.datasets: dict[str, DatasetInfo] = {}
        self.documents: dict[str, DocumentInfo] = {}
        self.contents: dict[str, bytes] = {}
        self.chats: dict[str, dict[str, Any]] = {}

    def close(self) -> None:
        return None

    def __enter__(self) -> "MockRagFlowClient":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def health(self) -> EngineHealth:
        return EngineHealth(
            status="ok",
            db="ok",
            redis="ok",
            doc_engine="ok",
            storage="ok",
            message_queue="ok",
            raw={"mock": True},
        )

    def list_datasets(
        self,
        *,
        page: int = 1,
        page_size: int = 30,
        name: str | None = None,
        dataset_id: str | None = None,
    ) -> list[DatasetInfo]:
        items = list(self.datasets.values())
        if dataset_id:
            items = [item for item in items if item.id == dataset_id]
        if name:
            items = [item for item in items if name.lower() in item.name.lower()]
        start = max(0, (page - 1) * page_size)
        return items[start : start + page_size]

    def get_dataset(self, dataset_id: str) -> DatasetInfo | None:
        return self.datasets.get(dataset_id)

    def create_dataset(
        self,
        name: str,
        *,
        language: str = "Chinese",
        parser_id: str | None = None,
        embedding_model: str | None = None,
        parser_config: dict[str, Any] | None = None,
    ) -> DatasetInfo:
        dataset_id = uuid.uuid4().hex
        dataset = DatasetInfo(
            id=dataset_id,
            name=name,
            embedding_model=embedding_model or "mock-embedding",
            raw={
                "id": dataset_id,
                "name": name,
                "language": language,
                "parser_id": parser_id or "general",
                "parser_config": parser_config or {},
            },
        )
        self.datasets[dataset_id] = dataset
        return dataset

    def update_dataset(self, dataset_id: str, payload: dict[str, Any]) -> None:
        dataset = self.datasets.get(dataset_id)
        if dataset is None:
            return
        dataset.raw.update(payload)
        if "name" in payload:
            dataset.name = str(payload["name"])

    def delete_datasets(self, ids: list[str] | None = None, *, delete_all: bool = False) -> None:
        if delete_all:
            self.datasets.clear()
            self.documents.clear()
            self.contents.clear()
            return
        for dataset_id in ids or []:
            self.datasets.pop(dataset_id, None)
            for doc_id, doc in list(self.documents.items()):
                if doc.dataset_id == dataset_id:
                    self.documents.pop(doc_id, None)
                    self.contents.pop(doc_id, None)

    def configure_keyword_only(self, dataset_id: str) -> dict[str, Any]:
        return {"mock": True, "dataset_id": dataset_id, "search_method": ["full_text"]}

    def upload_document(
        self,
        dataset_id: str,
        filename: str,
        content: bytes,
        *,
        content_type: str | None = None,
    ) -> DocumentInfo:
        del content_type
        document_id = uuid.uuid4().hex
        document = DocumentInfo(
            id=document_id,
            dataset_id=dataset_id,
            name=filename,
            size=len(content),
            status=ParseStatus.UPLOADED,
            raw_status="UNSTART",
            raw={"id": document_id, "dataset_id": dataset_id, "name": filename, "size": len(content)},
        )
        self.documents[document_id] = document
        self.contents[document_id] = content
        return document

    def list_documents(
        self,
        dataset_id: str,
        *,
        document_id: str | None = None,
        page: int = 1,
        page_size: int = 30,
    ) -> list[DocumentInfo]:
        items = [doc for doc in self.documents.values() if doc.dataset_id == dataset_id]
        if document_id:
            items = [doc for doc in items if doc.id == document_id]
        start = max(0, (page - 1) * page_size)
        return items[start : start + page_size]

    def get_document(self, dataset_id: str, document_id: str) -> DocumentInfo | None:
        items = self.list_documents(dataset_id, document_id=document_id, page=1, page_size=1)
        return items[0] if items else None

    def delete_documents(self, dataset_id: str, document_ids: list[str]) -> None:
        del dataset_id
        for document_id in document_ids:
            self.documents.pop(document_id, None)
            self.contents.pop(document_id, None)

    def update_document_metadata(
        self,
        dataset_id: str,
        document_id: str,
        meta_fields: dict[str, str],
    ) -> None:
        del dataset_id
        document = self.documents.get(document_id)
        if document is None:
            return
        document.raw["meta_fields"] = dict(meta_fields)

    def parse_documents(self, dataset_id: str, document_ids: list[str]) -> None:
        del dataset_id
        for document_id in document_ids:
            document = self.documents.get(document_id)
            if document is None:
                continue
            text = self.contents.get(document_id, b"").decode("utf-8", errors="ignore")
            document.status = ParseStatus.READY
            document.raw_status = "COMPLETED"
            document.chunk_count = max(1, text.count("\n\n") + 1)
            document.progress = 1.0
            document.error_message = None

    def apply_parser_config(self, dataset_id: str) -> dict[str, Any]:
        return {"dataset_id": dataset_id, "updated_documents": 0, "unchanged_documents": 0}

    def retrieval(
        self,
        question: str,
        dataset_ids: list[str],
        *,
        document_ids: list[str] | None = None,
        page: int = 1,
        page_size: int = 30,
        similarity_threshold: float = 0.2,
        keywords_similarity_weight: float = 0.7,
        vector_similarity_weight: float | None = None,
        highlight: bool = True,
        keyword: bool = True,
        metadata_condition: dict[str, Any] | None = None,
    ) -> list[RetrievedChunk]:
        del page, similarity_threshold, keywords_similarity_weight, vector_similarity_weight, keyword
        tokens = {token for token in re.findall(r"[a-zA-Z0-9]+", question.lower()) if len(token) > 1}
        chunks: list[RetrievedChunk] = []
        for document in self.documents.values():
            if document.dataset_id not in dataset_ids:
                continue
            if document_ids and document.id not in document_ids:
                continue
            if document.status != ParseStatus.READY:
                continue
            if not _matches_metadata(document.raw.get("meta_fields"), metadata_condition):
                continue
            text = self.contents.get(document.id, b"").decode("utf-8", errors="ignore")
            lowered = text.lower()
            if tokens and not any(token in lowered for token in tokens):
                continue
            snippet = text[:600]
            highlighted = snippet
            if highlight:
                for token in tokens:
                    highlighted = re.sub(re.escape(token), f"<em>{token}</em>", highlighted, flags=re.I)
            chunks.append(
                RetrievedChunk(
                    chunk_id=uuid.uuid4().hex[:16],
                    document_id=document.id,
                    document_name=document.name,
                    content=snippet,
                    highlight=highlighted,
                    similarity=0.9,
                    dataset_id=document.dataset_id,
                    raw={"mock": True},
                )
            )
        return chunks[:page_size]

    def create_chat(
        self,
        name: str,
        dataset_ids: list[str],
        *,
        prompt_config: dict[str, Any] | None = None,
        llm_id: str | None = None,
        llm_setting: dict[str, Any] | None = None,
        similarity_threshold: float | None = None,
        keywords_similarity_weight: float | None = None,
        vector_similarity_weight: float | None = None,
        top_n: int | None = None,
    ) -> str:
        del llm_setting, similarity_threshold, keywords_similarity_weight, vector_similarity_weight, top_n
        chat_id = uuid.uuid4().hex
        self.chats[chat_id] = {
            "id": chat_id,
            "name": name,
            "dataset_ids": dataset_ids,
            "prompt_config": prompt_config or {},
            "llm_id": llm_id,
        }
        return chat_id

    def delete_chats(self, ids: list[str] | None = None, *, delete_all: bool = False) -> None:
        if delete_all:
            self.chats.clear()
            return
        for chat_id in ids or []:
            self.chats.pop(chat_id, None)

    def chat_completion(
        self,
        *,
        messages: list[dict[str, str]] | None = None,
        question: str | None = None,
        chat_id: str | None = None,
        session_id: str | None = None,
        llm_id: str | None = None,
        stream: bool = False,
    ) -> ChatResult:
        del llm_id, stream
        prompt = question or (messages[-1]["content"] if messages else "")
        chunks = []
        if chat_id and chat_id in self.chats:
            chunks = self.retrieval(prompt, self.chats[chat_id]["dataset_ids"])
        reference = {
            "chunks": [
                {
                    "content": chunk.content,
                    "document_id": chunk.document_id,
                    "document_keyword": chunk.document_name,
                    "similarity": chunk.similarity,
                }
                for chunk in chunks
            ],
            "mock": True,
        }
        if chunks:
            answer = f"根据现有材料：{chunks[0].content[:200]}"
        else:
            answer = "现有材料中没有相关依据。"
        return ChatResult(
            answer=answer,
            reference=reference,
            session_id=session_id or uuid.uuid4().hex,
            message_id=uuid.uuid4().hex,
            raw={"mock": True},
        )

    def stream_chat(
        self,
        *,
        messages: list[dict[str, str]] | None = None,
        question: str | None = None,
        chat_id: str | None = None,
        session_id: str | None = None,
        llm_id: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        result = self.chat_completion(
            messages=messages,
            question=question,
            chat_id=chat_id,
            session_id=session_id,
            llm_id=llm_id,
            stream=True,
        )
        for char in result.answer:
            yield {"answer": char}
        yield {
            "answer": "",
            "reference": result.reference,
            "session_id": result.session_id,
            "message_id": result.message_id,
            "done": True,
        }

    def agent_chat_completion(
        self,
        agent_id: str,
        question: str,
        *,
        stream: bool = False,
        session_id: str | None = None,
        inputs: dict[str, Any] | None = None,
        user_id: str | None = None,
        return_trace: bool = False,
        read_timeout: float | None = None,
    ) -> ChatResult:
        del agent_id, user_id, return_trace, read_timeout
        dataset_ids = _input_values(inputs, ("ds1", "ds2", "ds3"))
        allowed = _input_material_ids(inputs)
        chunks: list[RetrievedChunk] = []
        if allowed is not None:
            tokens = {
                token
                for token in re.findall(r"[a-zA-Z0-9]+", question.lower())
                if len(token) > 1
            }
            for document in self.documents.values():
                if dataset_ids and document.dataset_id not in dataset_ids:
                    continue
                if document.status != ParseStatus.READY:
                    continue
                meta = document.raw.get("meta_fields")
                material_id = str((meta or {}).get("material_id", ""))
                if material_id not in allowed:
                    continue
                text = self.contents.get(document.id, b"").decode("utf-8", errors="ignore")
                if tokens and not any(token in text.lower() for token in tokens):
                    continue
                chunks.append(
                    RetrievedChunk(
                        chunk_id=uuid.uuid4().hex[:16],
                        document_id=document.id,
                        document_name=document.name,
                        content=text[:600],
                        similarity=0.9,
                        dataset_id=document.dataset_id,
                        raw={"mock": True},
                    )
                )
        reference = {
            "chunks": [
                {
                    "content": chunk.content,
                    "document_id": chunk.document_id,
                    "document_name": chunk.document_name,
                    "similarity": chunk.similarity,
                }
                for chunk in chunks[:8]
            ],
            "total": len(chunks),
            "mock": True,
        }
        answer = (
            f"根据现有材料：{chunks[0].content[:200]}"
            if chunks
            else "现有材料中没有相关依据。"
        )
        return ChatResult(
            answer=answer,
            reference=reference,
            session_id=session_id or uuid.uuid4().hex,
            message_id=uuid.uuid4().hex,
            raw={"mock": True},
        )


def _input_values(inputs: dict[str, Any] | None, names: tuple[str, ...]) -> list[str]:
    values: list[str] = []
    for name in names:
        item = (inputs or {}).get(name)
        value = item.get("value") if isinstance(item, dict) else item
        if value:
            values.append(str(value))
    return values


def _input_material_ids(inputs: dict[str, Any] | None) -> set[str] | None:
    item = (inputs or {}).get("filter_value")
    value = item.get("value") if isinstance(item, dict) else item
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = json.loads(value)
    except ValueError:
        return None
    if not isinstance(parsed, list):
        return None
    return {str(part) for part in parsed}


def _matches_metadata(
    meta_fields: object, condition: dict[str, Any] | None
) -> bool:
    if not condition:
        return True
    meta = meta_fields if isinstance(meta_fields, dict) else {}
    checks = [
        _match_condition(meta, item)
        for item in condition.get("conditions", [])
        if isinstance(item, dict)
    ]
    if not checks:
        return True
    return any(checks) if condition.get("logic") == "or" else all(checks)


def _match_condition(meta: dict, item: dict[str, Any]) -> bool:
    name = str(item.get("name", ""))
    actual = meta.get(name)
    expected = item.get("value")
    operator = str(item.get("comparison_operator", "="))
    if operator == "empty":
        return not actual
    if operator == "not empty":
        return bool(actual)
    if actual is None:
        return operator == "≠"
    actual_text = str(actual)
    expected_text = "" if expected is None else str(expected)
    if operator in {"=", "is"}:
        return actual_text == expected_text
    if operator in {"≠", "not is"}:
        return actual_text != expected_text
    if operator == "contains":
        return expected_text in actual_text
    if operator == "not contains":
        return expected_text not in actual_text
    if operator == "start with":
        return actual_text.startswith(expected_text)
    if operator == "end with":
        return actual_text.endswith(expected_text)
    if operator == "in":
        return actual_text in {part.strip() for part in expected_text.split(",")}
    if operator == "not in":
        return actual_text not in {part.strip() for part in expected_text.split(",")}
    return False
