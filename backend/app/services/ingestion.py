from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.errors import ApiError, ErrorCode
from app.core.redis_client import bump_authz_version
from app.core.time_utils import isoformat_cst
from app.db.enums import ParseStatus
from app.db.models import Material
from app.engine.datasets import ensure_project_datasets
from app.engine.errors import EngineBusyError, EngineFailure
from app.engine.factory import get_engine_client
from app.services.engine_errors import raise_engine_api_error
from app.services.metadata import material_metadata

MAX_PARSE_RETRIES = 3
TRANSIENT_KINDS = {"auth", "permission", "timeout", "unavailable"}


@dataclass
class ParseSnapshot:
    material: Material
    progress: int = 0
    engine_code: int | None = None


def can_reparse(material: Material) -> bool:
    return (
        material.parse_status in {ParseStatus.UPLOADED, ParseStatus.FAILED}
        and bool(material.ragflow_doc_id)
        and material.retry_count < MAX_PARSE_RETRIES
    )


def _engine(client, db: Session, project_id: int):
    if client is not None:
        return client
    return get_engine_client(db=db, project_id=project_id)


def _truncate(message: str | None, fallback: str) -> str:
    return (message or fallback)[:1000]


def _progress_percent(value: float) -> int:
    percent = value * 100 if value <= 1 else value
    return max(0, min(100, int(round(percent))))


def ingest_material(
    db: Session,
    material: Material,
    content: bytes,
    *,
    content_type: str | None = None,
    client=None,
) -> ParseSnapshot:
    """把材料送入项目对应密级的数据集并触发解析。

    幂等：已有 ragflow_doc_id 时不重复上传，只补触发解析。
    """
    if material.parse_status == ParseStatus.READY:
        return ParseSnapshot(material, 100)

    engine = _engine(client, db, material.project_id)

    if not material.ragflow_doc_id:
        try:
            datasets = ensure_project_datasets(db, material.project_id, client=engine)
        except EngineBusyError:
            return ParseSnapshot(material, 0, 106)
        except EngineFailure as exc:
            raise_engine_api_error(exc)
        dataset_id = datasets.get(material.classification.value)
        if dataset_id is None:
            raise ApiError(ErrorCode.INTERNAL_ERROR, "项目数据集映射缺失")

        try:
            document = engine.upload_document(
                dataset_id,
                material.filename,
                content,
                content_type=content_type or material.mime_type,
            )
        except EngineBusyError:
            # 上传阶段被 106 拒绝时尚未拿到 doc，保持 uploaded，避免无 doc 的假解析态。
            material.parse_status = ParseStatus.UPLOADED
            material.parse_error = "知识服务正在处理，请稍后重新上传"
            db.commit()
            return ParseSnapshot(material, 0, 106)
        except EngineFailure as exc:
            # 上传阶段尚未产生 doc，瞬态/鉴权故障保持 uploaded，便于恢复后重新上传或重试。
            material.parse_status = (
                ParseStatus.UPLOADED
                if exc.kind in TRANSIENT_KINDS
                else ParseStatus.FAILED
            )
            material.parse_error = _truncate(exc.message, "材料入库失败")
            db.commit()
            raise_engine_api_error(exc)

        material.dataset_id = document.dataset_id or dataset_id
        material.ragflow_doc_id = document.id
        material.parse_status = ParseStatus.PARSING
        material.parse_error = None

    if not material.dataset_id:
        material.parse_status = ParseStatus.FAILED
        material.parse_error = "材料缺少数据集归属，请重新上传"
        db.commit()
        raise ApiError(ErrorCode.INTERNAL_ERROR, material.parse_error)

    try:
        engine.update_document_metadata(
            material.dataset_id,
            material.ragflow_doc_id,
            material_metadata(material),
        )
    except EngineBusyError:
        material.parse_status = ParseStatus.UPLOADED
        material.parse_error = "知识服务正在处理，请稍后重试解析"
        db.commit()
        return ParseSnapshot(material, 0, 106)
    except EngineFailure as exc:
        material.parse_status = ParseStatus.FAILED
        material.parse_error = _truncate(exc.message, "材料元数据写入失败")
        db.commit()
        raise_engine_api_error(exc)

    try:
        engine.parse_documents(material.dataset_id, [material.ragflow_doc_id])
    except EngineBusyError:
        material.parse_status = ParseStatus.PARSING
        material.parse_error = None
        db.commit()
        return ParseSnapshot(material, 0, 106)
    except EngineFailure as exc:
        material.parse_status = (
            ParseStatus.PARSING if exc.kind in TRANSIENT_KINDS else ParseStatus.FAILED
        )
        material.parse_error = _truncate(exc.message, "触发解析失败")
        db.commit()
        raise_engine_api_error(exc)

    material.parse_status = ParseStatus.PARSING
    material.parse_error = None
    db.commit()
    return ParseSnapshot(material, 0)


def refresh_parse_status(db: Session, material: Material, *, client=None) -> ParseSnapshot:
    if material.parse_status == ParseStatus.READY:
        return ParseSnapshot(material, 100)
    if material.parse_status == ParseStatus.FAILED:
        return ParseSnapshot(material, 0)
    if not material.ragflow_doc_id or not material.dataset_id:
        return ParseSnapshot(material, 0)

    engine = _engine(client, db, material.project_id)
    try:
        document = engine.get_document(material.dataset_id, material.ragflow_doc_id)
    except EngineBusyError:
        return ParseSnapshot(material, 0, 106)
    except EngineFailure as exc:
        raise_engine_api_error(exc)

    if document is None:
        material.parse_status = ParseStatus.FAILED
        material.parse_error = "引擎中未找到该文档，请重试解析"
        db.commit()
        return ParseSnapshot(material, 0)

    progress = _progress_percent(document.progress)
    material.parse_status = document.status
    if document.status == ParseStatus.READY:
        progress = 100
        material.parse_error = None
    elif document.status == ParseStatus.FAILED:
        progress = 0
        material.parse_error = _truncate(document.error_message, "解析失败")
    else:
        material.parse_error = None

    db.commit()
    if material.parse_status == ParseStatus.READY:
        bump_authz_version(material.project_id)
    return ParseSnapshot(material, progress)


def reparse_material(db: Session, material: Material, *, client=None) -> ParseSnapshot:
    if material.parse_status == ParseStatus.PARSING:
        return ParseSnapshot(material, 0, 106)
    if material.parse_status == ParseStatus.READY:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "材料已解析完成，无需重试")
    if not material.ragflow_doc_id or not material.dataset_id:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "材料未成功入库，请重新上传")
    if material.retry_count >= MAX_PARSE_RETRIES:
        raise ApiError(ErrorCode.MATERIAL_NOT_READY, "解析重试次数已达上限")

    engine = _engine(client, db, material.project_id)
    material.retry_count += 1

    try:
        engine.update_document_metadata(
            material.dataset_id,
            material.ragflow_doc_id,
            material_metadata(material),
        )
    except EngineBusyError:
        db.commit()
        return ParseSnapshot(material, 0, 106)
    except EngineFailure as exc:
        material.parse_status = ParseStatus.FAILED
        material.parse_error = _truncate(exc.message, "材料元数据写入失败")
        db.commit()
        raise_engine_api_error(exc)

    try:
        engine.parse_documents(material.dataset_id, [material.ragflow_doc_id])
    except EngineBusyError:
        material.parse_status = ParseStatus.PARSING
        material.parse_error = None
        db.commit()
        return ParseSnapshot(material, 0, 106)
    except EngineFailure as exc:
        material.parse_status = (
            ParseStatus.PARSING if exc.kind in TRANSIENT_KINDS else ParseStatus.FAILED
        )
        material.parse_error = _truncate(exc.message, "重试解析失败")
        db.commit()
        raise_engine_api_error(exc)

    material.parse_status = ParseStatus.PARSING
    material.parse_error = None
    db.commit()
    return ParseSnapshot(material, 0)


def snapshot_payload(snapshot: ParseSnapshot) -> dict:
    material = snapshot.material
    return {
        "material_id": material.id,
        "parse_status": material.parse_status.value,
        "progress": snapshot.progress,
        "engine_code": snapshot.engine_code,
        "error_message": material.parse_error,
        "retry_count": material.retry_count,
        "can_reparse": can_reparse(material),
        "updated_at": isoformat_cst(material.updated_at),
    }