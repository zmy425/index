from __future__ import annotations

import logging
from collections import Counter

from fastapi import UploadFile
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import Principal
from app.core.authz import get_policy
from app.core.errors import ApiError, ErrorCode
from app.core.time_utils import isoformat_cst
from app.db.enums import (
    Classification,
    MaterialType,
    ParseStatus,
    ProjectStatus,
)
from app.db.models import Material, MaterialVersion, Project, UploadIdempotency, User
from app.db.session import SessionLocal
from app.engine.factory import get_engine_client
from app.services.access import ensure_material_visible, ensure_project_access, is_project_teacher
from app.services.classification import (
    ClassificationDecision,
    classification_audit_detail,
    resolve_upload_classification,
)
from app.services.ingestion import ingest_material
from app.services.projects import visible_project_ids
from app.services.storage import (
    StoredFile,
    build_download_url,
    read_bytes,
    save_upload,
)

logger = logging.getLogger(__name__)


def _coerce_type(value: str | MaterialType) -> MaterialType:
    try:
        return value if isinstance(value, MaterialType) else MaterialType(value)
    except ValueError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "材料类型不合法") from exc


def _coerce_classification(value: str | Classification) -> Classification:
    try:
        return value if isinstance(value, Classification) else Classification(value)
    except ValueError as exc:
        raise ApiError(ErrorCode.CLASSIFICATION_INVALID) from exc


def _coerce_parse_status(value: str | ParseStatus) -> ParseStatus:
    try:
        return value if isinstance(value, ParseStatus) else ParseStatus(value)
    except ValueError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "解析状态不合法") from exc


def ensure_project_uploadable(project: Project) -> None:
    if project.status != ProjectStatus.ACTIVE:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "仅进行中的项目可以上传材料")


def _uploader_brief(db: Session, uploader_id: int) -> dict:
    uploader = db.get(User, uploader_id)
    return {"id": uploader_id, "name": uploader.name if uploader else ""}


def material_payload(
    db: Session,
    material: Material,
    *,
    uploader: dict | None = None,
    project_name: str | None = None,
) -> dict:
    if project_name is None:
        project = db.get(Project, material.project_id)
        project_name = project.name if project else ""
    return {
        "id": material.id,
        "project_id": material.project_id,
        "project_name": project_name,
        "type": material.type.value,
        "classification": material.classification.value,
        "title": material.title,
        "filename": material.filename,
        "size": material.size,
        "uploader": uploader or _uploader_brief(db, material.uploader_id),
        "current_version": material.current_version,
        "parse_status": material.parse_status.value,
        "created_at": isoformat_cst(material.created_at),
    }


def version_payload(
    db: Session,
    version: MaterialVersion,
    *,
    uploader: dict | None = None,
) -> dict:
    return {
        "version_no": version.version_no,
        "filename": version.filename,
        "size": version.size,
        "uploader": uploader or _uploader_brief(db, version.uploader_id),
        "is_current": version.is_current,
        "created_at": isoformat_cst(version.created_at),
    }


def list_materials(
    db: Session,
    principal: Principal,
    project_id: int,
    *,
    page: int = 1,
    page_size: int = 10,
    material_type: str | None = None,
    classification: str | None = None,
    parse_status: str | None = None,
) -> dict:
    project = ensure_project_access(db, principal, project_id)
    page = max(1, page)
    page_size = min(100, max(1, page_size))

    stmt = select(Material).where(Material.project_id == project_id)
    if material_type:
        stmt = stmt.where(Material.type == _coerce_type(material_type))
    if classification:
        stmt = stmt.where(Material.classification == _coerce_classification(classification))
    if parse_status:
        stmt = stmt.where(Material.parse_status == _coerce_parse_status(parse_status))

    rows = list(
        db.execute(
            stmt.order_by(Material.created_at.desc(), Material.id.desc())
        ).scalars()
    )
    policy = get_policy()
    visible = [
        material
        for material in rows
        if policy.classification_visible(
            principal.roles,
            material.classification.value,
            material.uploader_id == principal.user.id,
        )
    ]
    total = len(visible)
    start = (page - 1) * page_size
    page_rows = visible[start : start + page_size]
    uploader_ids = {material.uploader_id for material in page_rows}
    uploaders = {
        user.id: {"id": user.id, "name": user.name}
        for user in db.execute(select(User).where(User.id.in_(uploader_ids))).scalars()
    }
    items = [
        material_payload(
            db,
            material,
            uploader=uploaders.get(material.uploader_id),
            project_name=project.name,
        )
        for material in page_rows
    ]
    return {"items": items, "page": page, "page_size": page_size, "total": total}


def list_materials_across_projects(
    db: Session,
    principal: Principal,
    *,
    page: int = 1,
    page_size: int = 10,
    project_id: int | None = None,
    material_type: str | None = None,
    classification: str | None = None,
    parse_status: str | None = None,
    keyword: str | None = None,
) -> dict:
    page = max(1, page)
    page_size = min(100, max(1, page_size))

    if project_id is not None:
        project = ensure_project_access(db, principal, project_id)
        project_ids = [project.id]
        project_names = {project.id: project.name}
    else:
        project_ids = visible_project_ids(db, principal)
        if not project_ids:
            return {"items": [], "page": page, "page_size": page_size, "total": 0}
        project_names = {
            project.id: project.name
            for project in db.execute(
                select(Project).where(Project.id.in_(project_ids))
            ).scalars()
        }

    stmt = select(Material).where(Material.project_id.in_(project_ids))
    if material_type:
        stmt = stmt.where(Material.type == _coerce_type(material_type))
    if classification:
        stmt = stmt.where(Material.classification == _coerce_classification(classification))
    if parse_status:
        stmt = stmt.where(Material.parse_status == _coerce_parse_status(parse_status))
    if keyword:
        pattern = f"%{keyword.strip()}%"
        stmt = stmt.where(or_(Material.title.ilike(pattern), Material.filename.ilike(pattern)))

    rows = list(
        db.execute(
            stmt.order_by(Material.created_at.desc(), Material.id.desc())
        ).scalars()
    )
    policy = get_policy()
    visible = [
        material
        for material in rows
        if policy.classification_visible(
            principal.roles,
            material.classification.value,
            material.uploader_id == principal.user.id,
        )
    ]
    total = len(visible)
    start = (page - 1) * page_size
    page_rows = visible[start : start + page_size]
    uploader_ids = {material.uploader_id for material in page_rows}
    uploaders = {
        user.id: {"id": user.id, "name": user.name}
        for user in db.execute(select(User).where(User.id.in_(uploader_ids))).scalars()
    }
    items = [
        material_payload(
            db,
            material,
            uploader=uploaders.get(material.uploader_id),
            project_name=project_names.get(material.project_id, ""),
        )
        for material in page_rows
    ]
    return {"items": items, "page": page, "page_size": page_size, "total": total}


def get_material(db: Session, principal: Principal, material_id: int) -> Material:
    material = db.get(Material, material_id)
    if material is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    return ensure_material_visible(db, principal, material)


def _idempotent_material(
    db: Session,
    user_id: int,
    idem_key: str | None,
) -> Material | None:
    if not idem_key:
        return None
    row = db.execute(
        select(UploadIdempotency).where(
            UploadIdempotency.user_id == user_id,
            UploadIdempotency.idem_key == idem_key,
        )
    ).scalars().first()
    if row is None:
        return None
    return db.get(Material, row.material_id)


def upload_material(
    db: Session,
    principal: Principal,
    project_id: int,
    *,
    upload: UploadFile,
    material_type: str,
    title: str,
    classification: str | None,
    reason: str | None,
    idem_key: str | None,
) -> tuple[Material, ClassificationDecision, bool]:
    project = ensure_project_access(db, principal, project_id)
    ensure_project_uploadable(project)

    existing = _idempotent_material(db, principal.user.id, idem_key)
    if existing is not None:
        return existing, resolve_upload_classification(material_type, classification, reason), False

    material_type_value = _coerce_type(material_type)
    decision = resolve_upload_classification(material_type_value, classification, reason)
    if decision.escalated and "teacher" not in principal.roles:
        raise ApiError(ErrorCode.ACTION_FORBIDDEN, "仅教师可以上调材料密级")
    stored: StoredFile = save_upload(upload, project_id=project_id)

    material = Material(
        project_id=project_id,
        type=material_type_value,
        classification=decision.classification,
        title=title.strip(),
        uploader_id=principal.user.id,
        current_version=1,
        storage_key=stored.storage_key,
        filename=stored.filename,
        size=stored.size,
        mime_type=stored.mime_type,
        parse_status=ParseStatus.UPLOADED,
        retry_count=0,
    )
    db.add(material)
    db.flush()
    db.add(
        MaterialVersion(
            material_id=material.id,
            version_no=1,
            storage_key=stored.storage_key,
            filename=stored.filename,
            size=stored.size,
            mime_type=stored.mime_type,
            uploader_id=principal.user.id,
            is_current=True,
        )
    )
    if idem_key:
        db.add(
            UploadIdempotency(
                user_id=principal.user.id,
                idem_key=idem_key,
                project_id=project_id,
                material_id=material.id,
            )
        )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = _idempotent_material(db, principal.user.id, idem_key)
        if existing is not None:
            return existing, decision, False
        raise
    db.refresh(material)
    return material, decision, True


def list_versions(db: Session, principal: Principal, material_id: int) -> list[dict]:
    material = get_material(db, principal, material_id)
    versions = list(
        db.execute(
            select(MaterialVersion)
            .where(MaterialVersion.material_id == material.id)
            .order_by(MaterialVersion.version_no.desc())
        ).scalars()
    )
    uploader_ids = {version.uploader_id for version in versions}
    uploaders = {
        user.id: {"id": user.id, "name": user.name}
        for user in db.execute(select(User).where(User.id.in_(uploader_ids))).scalars()
    }
    return [
        version_payload(db, version, uploader=uploaders.get(version.uploader_id))
        for version in versions
    ]


def upload_version(
    db: Session,
    principal: Principal,
    material_id: int,
    *,
    upload: UploadFile,
) -> tuple[Material, MaterialVersion, str | None, str | None]:
    material = get_material(db, principal, material_id)
    if material.uploader_id != principal.user.id and not is_project_teacher(
        db, principal.user.id, material.project_id
    ):
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)

    project = db.get(Project, material.project_id)
    if project is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    ensure_project_uploadable(project)

    version_no = (
        db.execute(
            select(func.max(MaterialVersion.version_no)).where(
                MaterialVersion.material_id == material.id
            )
        ).scalar_one()
        or material.current_version
    ) + 1
    stored = save_upload(upload, project_id=material.project_id)
    old_doc_id = material.ragflow_doc_id
    old_dataset_id = material.dataset_id

    db.execute(
        update(MaterialVersion)
        .where(MaterialVersion.material_id == material.id)
        .values(is_current=False)
    )
    version = MaterialVersion(
        material_id=material.id,
        version_no=version_no,
        storage_key=stored.storage_key,
        filename=stored.filename,
        size=stored.size,
        mime_type=stored.mime_type,
        uploader_id=principal.user.id,
        is_current=True,
    )
    db.add(version)
    material.current_version = version_no
    material.storage_key = stored.storage_key
    material.filename = stored.filename
    material.size = stored.size
    material.mime_type = stored.mime_type
    material.parse_status = ParseStatus.UPLOADED
    material.ragflow_doc_id = None
    material.dataset_id = None
    material.retry_count = 0
    material.parse_error = None
    db.commit()
    db.refresh(material)
    db.refresh(version)
    return material, version, old_doc_id, old_dataset_id


def download_payload(
    db: Session,
    request,
    principal: Principal,
    material_id: int,
    *,
    version_no: int | None,
) -> dict:
    material = get_material(db, principal, material_id)
    target_no = version_no or material.current_version
    version = db.execute(
        select(MaterialVersion).where(
            MaterialVersion.material_id == material.id,
            MaterialVersion.version_no == target_no,
        )
    ).scalars().first()
    if version is None and version_no is not None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    # 兼容历史数据：没有版本行的旧材料使用 Material 当前文件字段。
    return build_download_url(request, material_id=material.id, version_no=target_no)


def readiness(db: Session, principal: Principal, project_id: int) -> dict:
    project = ensure_project_access(db, principal, project_id)
    rows = db.execute(
        select(Material).where(
            Material.project_id == project_id,
            Material.parse_status == ParseStatus.READY,
        )
    ).scalars()
    counter = Counter(material.type for material in rows)
    required = list(MaterialType)
    items = [
        {
            "type": material_type.value,
            "state": "ok" if counter[material_type] > 0 else "missing",
            "present_count": counter[material_type],
        }
        for material_type in required
    ]
    missing = [item for item in items if item["state"] == "missing"]
    return {
        "project_id": project.id,
        "stage": project.stage.value,
        "required_types": [material_type.value for material_type in required],
        "missing_types": [item["type"] for item in missing],
        "ready_count": len(required) - len(missing),
        "missing_count": len(missing),
        "items": items,
    }


def ingest_material_job(
    material_id: int,
    *,
    old_doc_id: str | None = None,
    old_dataset_id: str | None = None,
) -> None:
    db = SessionLocal()
    engine = None
    try:
        material = db.get(Material, material_id)
        if material is None:
            return
        content = read_bytes(material.storage_key)
        engine = get_engine_client(db=db, project_id=material.project_id)
        ingest_material(
            db,
            material,
            content,
            content_type=material.mime_type,
            client=engine,
        )
        if old_doc_id and old_dataset_id and material.ragflow_doc_id:
            try:
                engine.delete_documents(old_dataset_id, [old_doc_id])
            except Exception:
                logger.warning(
                    "failed to delete replaced material document material=%s doc=%s",
                    material_id,
                    old_doc_id,
                )
    except Exception:
        logger.exception("material ingestion failed material=%s", material_id)
        db.rollback()
        material = db.get(Material, material_id)
        if material is not None:
            material.parse_status = ParseStatus.FAILED
            material.parse_error = "材料入库失败，请重试解析或重新上传"
            db.commit()
    finally:
        if engine is not None and hasattr(engine, "close"):
            try:
                engine.close()
            except Exception:
                logger.exception("failed to close engine material=%s", material_id)
        db.close()
