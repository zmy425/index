from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

import httpx

from app.core.config import get_settings
from app.engine.errors import EngineBusyError, EngineFailure, classify
from app.engine.models import (
    ChatResult,
    DatasetInfo,
    DocumentInfo,
    EngineHealth,
    RetrievedChunk,
    parse_status_from_engine,
)


THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
THINK_OPEN_RE = re.compile(r"<think>.*$", re.DOTALL | re.IGNORECASE)


def _strip_thinking(text: str) -> str:
    text = THINK_BLOCK_RE.sub("", text)
    text = THINK_OPEN_RE.sub("", text)
    return text.replace("<think>", "").replace("</think>", "")


def _normalize_chat_events(events: Iterator[Any]) -> Iterator[dict[str, Any]]:
    """RagFlow 把推理过程混在 answer 里，最终事件还会重复最后一段增量。"""
    thinking = False
    last_answer = ""
    accumulated = ""
    for event in events:
        if not isinstance(event, dict):
            continue
        if event.get("start_to_think"):
            thinking = True
            continue
        if event.get("end_to_think"):
            thinking = False
            continue
        if thinking:
            continue
        answer = event.get("answer")
        if isinstance(answer, str):
            cleaned = _strip_thinking(answer)
            if cleaned != answer:
                event = {**event, "answer": cleaned}
                answer = cleaned
            if event.get("final") and answer and answer in (last_answer, accumulated):
                event = {**event, "answer": ""}
                answer = ""
            if answer:
                accumulated += answer
                last_answer = answer
        yield event


# create_chat/delete_chats/health/apply_parser_config are tooling-only; production uses the six ADR-001 capabilities.
class RagFlowClient:
    """RagFlow 1.0 HTTP API Adapter.

    所有业务代码只通过本类访问引擎。调用方不得自行拼接 Authorization、
    dataset_id 或 user_id；数据集白名单必须由平台侧算好后传入。
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        connect_timeout: float = 5.0,
        read_timeout: float = 30.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("ragflow api key is required")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._timeout = httpx.Timeout(read_timeout, connect=connect_timeout)
        self._http = http_client or httpx.Client(timeout=self._timeout)
        self._owns_http = http_client is None

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> "RagFlowClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            response = self._http.request(
                method,
                f"{self.base_url}{path}",
                headers=headers,
                params=params,
                json=json_body,
                files=files,
                data=data,
                timeout=timeout or self._timeout,
            )
        except httpx.TimeoutException as exc:
            raise EngineFailure(
                code=None,
                message="ragflow request timed out",
                http_status=504,
                kind="timeout",
                raw=str(exc),
            ) from exc
        except httpx.HTTPError as exc:
            raise EngineFailure(
                code=None,
                message=f"ragflow request failed: {exc}",
                kind="unavailable",
                raw=str(exc),
            ) from exc

        return self._parse_response(response)

    def _parse_response(self, response: httpx.Response) -> Any:
        try:
            body = response.json()
        except ValueError:
            if response.status_code >= 400:
                raise EngineFailure(
                    code=response.status_code,
                    message=response.text or "ragflow returned a non-json error",
                    http_status=response.status_code,
                )
            raise EngineFailure(
                code=None,
                message="ragflow returned non-json response",
                http_status=response.status_code,
                raw=response.text,
            )

        code = body.get("code") if isinstance(body, dict) else None
        message = ""
        if isinstance(body, dict):
            message = str(body.get("message") or body.get("msg") or "")
        if response.status_code >= 400 or (code is not None and int(code) != 0):
            kind = classify(response.status_code, int(code) if code is not None else None, message)
            if kind == "running":
                retry_after = 2.0
                try:
                    retry_after = float(response.headers.get("Retry-After", "2"))
                except ValueError:
                    pass
                raise EngineBusyError(
                    code=int(code) if code is not None else 106,
                    message=message or "operation still running",
                    http_status=response.status_code,
                    raw=body,
                    retry_after=retry_after,
                )
            raise EngineFailure(
                code=int(code) if code is not None else response.status_code,
                message=message or f"ragflow http {response.status_code}",
                http_status=response.status_code,
                raw=body,
                kind=kind,
            )

        if isinstance(body, dict):
            return body.get("data") if "data" in body else body
        return body

    def health(self) -> EngineHealth:
        data = self._request("GET", "/api/v1/system/healthz") or {}
        return EngineHealth(
            status=str(data.get("status", "")),
            db=str(data.get("db", "")),
            redis=str(data.get("redis", "")),
            doc_engine=str(data.get("doc_engine", "")),
            storage=str(data.get("storage", "")),
            message_queue=str(data.get("message_queue", "")),
            raw=data,
        )

    def list_datasets(
        self,
        *,
        page: int = 1,
        page_size: int = 30,
        name: str | None = None,
        dataset_id: str | None = None,
    ) -> list[DatasetInfo]:
        params: dict[str, Any] = {"page": page, "page_size": page_size}
        if name:
            params["name"] = name
        if dataset_id:
            params["id"] = dataset_id
        data = self._request("GET", "/api/v1/datasets", params=params)
        items = data if isinstance(data, list) else (data or {}).get("data", [])
        return [
            DatasetInfo(
                id=str(item.get("id", "")),
                name=str(item.get("name", "")),
                embedding_model=str(item.get("embedding_model", "")),
                raw=item,
            )
            for item in items
        ]

    def get_dataset(self, dataset_id: str) -> DatasetInfo | None:
        items = self.list_datasets(dataset_id=dataset_id, page=1, page_size=1)
        return items[0] if items else None

    def create_dataset(
        self,
        name: str,
        *,
        language: str = "Chinese",
        parser_id: str | None = None,
        embedding_model: str | None = None,
        parser_config: dict[str, Any] | None = None,
    ) -> DatasetInfo:
        settings = get_settings()
        body: dict[str, Any] = {
            "name": name,
            "language": language,
            "parse_type": 1,
            "parser_id": parser_id or settings.ragflow_default_parser,
        }
        if embedding_model:
            body["embedding_model"] = embedding_model
        if parser_config:
            body["parser_config"] = parser_config
        data = self._request("POST", "/api/v1/datasets", json_body=body) or {}
        return DatasetInfo(
            id=str(data.get("id", "")),
            name=str(data.get("name", name)),
            embedding_model=str(data.get("embedding_model", "")),
            raw=data,
        )

    def update_dataset(self, dataset_id: str, payload: dict[str, Any]) -> None:
        self._request("PUT", f"/api/v1/datasets/{dataset_id}", json_body=payload)

    def delete_datasets(self, ids: list[str] | None = None, *, delete_all: bool = False) -> None:
        body: dict[str, Any] = {"delete_all": delete_all}
        if ids:
            body["ids"] = ids
        self._request("DELETE", "/api/v1/datasets", json_body=body)

    def configure_keyword_only(self, dataset_id: str) -> dict[str, Any]:
        dataset = self.get_dataset(dataset_id)
        if dataset is None:
            raise EngineFailure(code=102, message=f"dataset not found: {dataset_id}", kind="request")
        parser_config = dict(dataset.raw.get("parser_config") or {})
        changed = False
        for key, value in list(parser_config.items()):
            if key.startswith("Tokenizer:") and isinstance(value, dict):
                value = dict(value)
                value["search_method"] = ["full_text"]
                parser_config[key] = value
                changed = True
        if changed:
            self.update_dataset(dataset_id, {"parser_config": parser_config})
        return parser_config

    def upload_document(
        self,
        dataset_id: str,
        filename: str,
        content: bytes,
        *,
        content_type: str | None = None,
    ) -> DocumentInfo:
        files = {"file": (filename, content, content_type or "application/octet-stream")}
        data = self._request(
            "POST",
            f"/api/v1/datasets/{dataset_id}/documents",
            params={"type": "local"},
            files=files,
        )
        item = data[0] if isinstance(data, list) and data else (data or {})
        return self._document_from_raw(item, dataset_id)

    def list_documents(
        self,
        dataset_id: str,
        *,
        document_id: str | None = None,
        page: int = 1,
        page_size: int = 30,
    ) -> list[DocumentInfo]:
        params: dict[str, Any] = {"page": page, "page_size": page_size}
        if document_id:
            params["id"] = document_id
        data = self._request("GET", f"/api/v1/datasets/{dataset_id}/documents", params=params) or {}
        items = data.get("docs", []) if isinstance(data, dict) else (data or [])
        return [self._document_from_raw(item, dataset_id) for item in items]

    def get_document(self, dataset_id: str, document_id: str) -> DocumentInfo | None:
        items = self.list_documents(dataset_id, document_id=document_id, page=1, page_size=1)
        return items[0] if items else None

    def _document_from_raw(self, item: dict[str, Any], dataset_id: str) -> DocumentInfo:
        event = item.get("latest_ingestion_event") or {}
        raw_status = str(item.get("ingestion_status") or item.get("run") or item.get("status") or "")
        return DocumentInfo(
            id=str(item.get("id", "")),
            dataset_id=str(item.get("dataset_id", dataset_id)),
            name=str(item.get("name", item.get("location", ""))),
            size=int(item.get("size") or 0),
            status=parse_status_from_engine(raw_status),
            raw_status=raw_status,
            chunk_count=int(item.get("chunk_count") or 0),
            progress=float(item.get("progress") or 0),
            error_message=(event.get("message") if isinstance(event, dict) else None),
            raw=item,
        )

    def delete_documents(self, dataset_id: str, document_ids: list[str]) -> None:
        self._request(
            "DELETE",
            f"/api/v1/datasets/{dataset_id}/documents",
            json_body={"ids": document_ids},
        )

    def update_document_metadata(
        self,
        dataset_id: str,
        document_id: str,
        meta_fields: dict[str, str],
    ) -> None:
        self._request(
            "PATCH",
            f"/api/v1/datasets/{dataset_id}/documents/{document_id}",
            json_body={"meta_fields": meta_fields},
        )

    def parse_documents(self, dataset_id: str, document_ids: list[str]) -> None:
        self._request(
            "POST",
            f"/api/v1/datasets/{dataset_id}/chunks",
            json_body={"document_ids": document_ids},
        )

    def apply_parser_config(self, dataset_id: str) -> dict[str, Any]:
        data = self._request(
            "POST", f"/api/v1/datasets/{dataset_id}/documents/apply-parser-config"
        )
        return data or {}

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
        body: dict[str, Any] = {
            "question": question,
            "dataset_ids": dataset_ids,
            "page": page,
            "page_size": page_size,
            "similarity_threshold": similarity_threshold,
            "keywords_similarity_weight": keywords_similarity_weight,
            "highlight": highlight,
            "keyword": keyword,
        }
        if document_ids:
            body["document_ids"] = document_ids
        if vector_similarity_weight is not None:
            body["vector_similarity_weight"] = vector_similarity_weight
        if metadata_condition is not None:
            body["metadata_condition"] = metadata_condition
        data = self._request("POST", "/api/v1/retrieval", json_body=body) or {}
        chunks = data.get("chunks", []) if isinstance(data, dict) else []
        return [
            RetrievedChunk(
                chunk_id=str(item.get("id", "")),
                document_id=str(item.get("document_id", "")),
                document_name=str(item.get("document_keyword", "")),
                content=str(item.get("content", "")),
                highlight=str(item.get("highlight", "")),
                similarity=float(item.get("similarity") or 0),
                vector_similarity=float(item.get("vector_similarity") or 0),
                dataset_id=str(item.get("dataset_id", "")),
                positions=list(item.get("positions") or []),
                raw=item,
            )
            for item in chunks
        ]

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
        body: dict[str, Any] = {"name": name, "dataset_ids": dataset_ids}
        if prompt_config:
            body["prompt_config"] = prompt_config
        if llm_id:
            body["llm_id"] = llm_id
        if llm_setting:
            body["llm_setting"] = llm_setting
        if similarity_threshold is not None:
            body["similarity_threshold"] = similarity_threshold
        if keywords_similarity_weight is not None:
            body["keywords_similarity_weight"] = keywords_similarity_weight
        if vector_similarity_weight is not None:
            body["vector_similarity_weight"] = vector_similarity_weight
        if top_n is not None:
            body["top_n"] = top_n
        data = self._request("POST", "/api/v1/chats", json_body=body) or {}
        return str(data.get("id", ""))

    def delete_chats(self, ids: list[str] | None = None, *, delete_all: bool = False) -> None:
        body: dict[str, Any] = {"delete_all": delete_all}
        if ids:
            body["ids"] = ids
        self._request("DELETE", "/api/v1/chats", json_body=body)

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
        body: dict[str, Any] = {"stream": stream}
        if question is not None:
            body["question"] = question
        if messages is not None:
            body["messages"] = messages
        if chat_id:
            body["chat_id"] = chat_id
        if session_id:
            body["session_id"] = session_id
        if llm_id:
            body["llm_id"] = llm_id
        data = self._request("POST", "/api/v1/chat/completions", json_body=body) or {}
        return ChatResult(
            answer=str(data.get("answer", "")),
            reference=dict(data.get("reference") or {}),
            session_id=str(data.get("session_id", "")),
            message_id=str(data.get("id", "")),
            raw=data,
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
        body: dict[str, Any] = {"stream": True}
        if question is not None:
            body["question"] = question
        if messages is not None:
            body["messages"] = messages
        if chat_id:
            body["chat_id"] = chat_id
        if session_id:
            body["session_id"] = session_id
        if llm_id:
            body["llm_id"] = llm_id
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "text/event-stream"}
        try:
            with self._http.stream(
                "POST",
                f"{self.base_url}/api/v1/chat/completions",
                headers=headers,
                json=body,
                timeout=self._timeout,
            ) as response:
                if response.status_code >= 400:
                    text = response.read().decode("utf-8", errors="replace")
                    raise EngineFailure(
                        code=response.status_code,
                        message=text or "ragflow stream failed",
                        http_status=response.status_code,
                    )
                yield from _normalize_chat_events(self._iter_sse(response))
        except httpx.TimeoutException as exc:
            raise EngineFailure(
                code=None, message="ragflow stream timed out", http_status=504, kind="timeout"
            ) from exc
        except httpx.HTTPError as exc:
            raise EngineFailure(
                code=None, message=f"ragflow stream failed: {exc}", kind="unavailable"
            ) from exc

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
        body: dict[str, Any] = {
            "agent_id": agent_id,
            "question": question,
            "stream": stream,
            "return_trace": return_trace,
        }
        if session_id:
            body["session_id"] = session_id
        if inputs:
            body["inputs"] = inputs
        if user_id:
            body["user_id"] = user_id
        data = self._request(
            "POST",
            "/api/v1/agents/chat/completions",
            json_body=body,
            timeout=read_timeout,
        ) or {}
        # agent 响应比 chat 多一层：data.data{content,reference} + data.session_id。
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        return ChatResult(
            answer=str(inner.get("content", "")),
            reference=dict(inner.get("reference") or {}),
            session_id=str(data.get("session_id", "")),
            message_id=str(data.get("message_id") or data.get("task_id") or ""),
            raw=data,
        )

    @staticmethod
    def _iter_sse(response: httpx.Response) -> Iterator[dict[str, Any]]:
        for line in response.iter_lines():
            if not line:
                continue
            payload = line[5:].strip() if line.startswith("data:") else line.strip()
            if payload in {"", "[DONE]"}:
                if payload == "[DONE]":
                    return
                continue
            try:
                obj = json.loads(payload)
            except json.JSONDecodeError:
                continue
            code = obj.get("code") if isinstance(obj, dict) else None
            if code is not None and int(code) != 0:
                raise EngineFailure(
                    code=int(code),
                    message=str(obj.get("message", "ragflow stream error")),
                    raw=obj,
                )
            yield obj.get("data", obj)
