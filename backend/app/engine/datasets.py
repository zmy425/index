from __future__ import annotations

import logging
import threading
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.redis_client import bump_authz_version
from app.db.enums import Classification
from app.db.models import DatasetMap

logger = logging.getLogger(__name__)

_project_locks: dict[int, threading.Lock] = {}
_project_locks_guard = threading.Lock()


def _project_lock(project_id: int) -> threading.Lock:
    with _project_locks_guard:
        lock = _project_locks.get(project_id)
        if lock is None:
            lock = threading.Lock()
            _project_locks[project_id] = lock
        return lock


def _load_mapping(db: Session, project_id: int) -> dict[str, str]:
    rows = db.execute(
        select(DatasetMap).where(DatasetMap.project_id == project_id)
    ).scalars()
    return {row.classification.value: row.ragflow_dataset_id for row in rows}


def _coerce(value: str | Classification) -> Classification:
    return value if isinstance(value, Classification) else Classification(value)


def dataset_name(project_id: int, classification: str | Classification) -> str:
    return f"kb_{project_id}_{_coerce(classification).value}"


def ensure_project_datasets(
    db: Session,
    project_id: int,
    client=None,
) -> dict[str, str]:
    """确保项目三个密级数据集存在，并返回 classification -> dataset_id 映射。

    数据集命名与 ADR-003 一致；平台只保存映射，不把 RagFlow 内部结构泄露给业务层。
    """
    if client is None:
        from app.engine.factory import get_engine_client

        client = get_engine_client(db=db, project_id=project_id)

    # 同项目并发上传时只允许一个请求创建/映射数据集，避免三联数据集重复。
    with _project_lock(project_id):
        # 切换 mock/真引擎后旧映射可能失效，先向引擎核实，查不到就丢弃重建。
        mapping: dict[str, str] = {}
        stale_removed = False
        rows = list(
            db.execute(
                select(DatasetMap).where(DatasetMap.project_id == project_id)
            ).scalars()
        )
        for row in rows:
            if client.get_dataset(row.ragflow_dataset_id) is None:
                logger.warning(
                    "drop stale dataset mapping project=%s classification=%s id=%s",
                    project_id,
                    row.classification.value,
                    row.ragflow_dataset_id,
                )
                db.delete(row)
                stale_removed = True
                continue
            mapping[row.classification.value] = row.ragflow_dataset_id
        if stale_removed:
            db.commit()

        pending: list[DatasetMap] = []
        for classification in Classification:
            key = classification.value
            if mapping.get(key):
                continue

            name = dataset_name(project_id, classification)
            found = client.list_datasets(name=name, page=1, page_size=10)
            match = next((item for item in found if item.name == name), None)
            if match is None:
                match = client.create_dataset(
                    name,
                    language="Chinese",
                    parser_id=get_settings().ragflow_default_parser,
                    embedding_model=get_settings().ragflow_embedding_model or None,
                )
                if get_settings().ragflow_embedding_mode == "keyword-only":
                    client.configure_keyword_only(match.id)
            pending.append(
                DatasetMap(
                    project_id=project_id,
                    classification=classification,
                    ragflow_dataset_id=match.id,
                )
            )
            mapping[key] = match.id
            logger.info(
                "dataset mapped project=%s classification=%s id=%s",
                project_id,
                key,
                match.id,
            )

        if pending:
            # 引擎侧全部成功后才落库；中途失败不写半套映射，重试会按名称复用已建数据集。
            db.add_all(pending)
            try:
                db.commit()
            except IntegrityError:
                # 多进程竞争时唯一约束兜底；回滚后以已落库的映射为准。
                db.rollback()
                mapping = _load_mapping(db, project_id)

        if pending or stale_removed:
            bump_authz_version(project_id)
        return mapping


def resolve_dataset_ids(
    db: Session,
    project_id: int,
    classifications: Iterable[str | Classification] | None = None,
) -> list[str]:
    stmt = select(DatasetMap).where(DatasetMap.project_id == project_id)
    rows = list(db.execute(stmt).scalars())
    if classifications is None:
        return [row.ragflow_dataset_id for row in rows]

    wanted = {_coerce(item).value for item in classifications}
    return [row.ragflow_dataset_id for row in rows if row.classification.value in wanted]
