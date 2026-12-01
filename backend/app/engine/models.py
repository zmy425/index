from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.db.enums import ParseStatus

STATUS_MAP = {
    "UNSTART": ParseStatus.UPLOADED,
    "0": ParseStatus.UPLOADED,
    "SCHEDULE": ParseStatus.PARSING,
    "5": ParseStatus.PARSING,
    "RUNNING": ParseStatus.PARSING,
    "1": ParseStatus.PARSING,
    "COMPLETED": ParseStatus.READY,
    "DONE": ParseStatus.READY,
    "3": ParseStatus.READY,
    "FAILED": ParseStatus.FAILED,
    "FAIL": ParseStatus.FAILED,
    "4": ParseStatus.FAILED,
    "CANCEL": ParseStatus.FAILED,
    "CANCELLED": ParseStatus.FAILED,
    "2": ParseStatus.FAILED,
}


def parse_status_from_engine(raw: object) -> ParseStatus:
    if raw is None:
        return ParseStatus.UPLOADED
    return STATUS_MAP.get(str(raw).strip().upper(), ParseStatus.UPLOADED)


@dataclass
class DatasetInfo:
    id: str
    name: str
    embedding_model: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class DocumentInfo:
    id: str
    dataset_id: str
    name: str
    size: int = 0
    status: ParseStatus = ParseStatus.UPLOADED
    raw_status: str = ""
    chunk_count: int = 0
    progress: float = 0.0
    error_message: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    document_name: str
    content: str
    highlight: str = ""
    similarity: float = 0.0
    vector_similarity: float = 0.0
    dataset_id: str = ""
    positions: list[Any] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class ChatResult:
    answer: str
    reference: dict[str, Any] = field(default_factory=dict)
    session_id: str = ""
    message_id: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class EngineHealth:
    status: str
    db: str = ""
    redis: str = ""
    doc_engine: str = ""
    storage: str = ""
    message_queue: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
