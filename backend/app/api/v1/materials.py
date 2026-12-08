from __future__ import annotations

import json
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    File,
    Form,
    Header,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DbSession, require_function
from app.core.audit import client_ip, write_audit
from app.core.context import get_request_id
from app.core.errors import ApiError, ErrorCode
from app.core.responses import envelope
from app.core.redis_client import bump_authz_version
from app.db.enums import AuditResult
from app.db.models import Material, MaterialVersion
from app.engine.errors import EngineBusyError, EngineFailure
from app.engine.factory import get_engine_client
from app.services.access import ensure_material_visible, is_project_teacher
from app.services.classification import classification_audit_detail, validate_adjustment
from app.services.engine_errors import DEGRADED_DATA, raise_engine_api_error
from app.services.metadata import material_metadata
from app.services.ingestion import (
    refresh_parse_status,
    reparse_material,
    snapshot_payload,
)
from app.services.materials import (
    download_payload,
    get_material,
    ingest_material_job,
    list_materials,
    list_materials_across_projects,
    list_versions,
    material_payload,
    readiness,
    upload_material,
    upload_version,
    version_payload,
)
from app.services.storage import parse_download_token, path_for_key

router = APIRouter(tags=["material"])

# 浏览器可直接内嵌渲染的格式；按扩展名判断，历史数据的 mime_type 多为 octet-stream
_PREVIEW_MEDIA_TYPES = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "txt": "text/plain",
    "md": "text/plain",
}


class ClassificationUpdateRequest(BaseModel):
    classification: str = Field(min_length=1, max_length=32)
    reason: str | None = Field(default=None, max_length=500)


@router.patch("/materials/{material_id}/classification")
def update_material_classification(
    material_id: int,
    body: ClassificationUpdateRequest,
    request: Request,
    db: DbSession,
    principal=require_function("material:classification:manage"),
) -> dict:
    material = db.get(Material, material_id)
    if material is None or not is_project_teacher(db, principal.user.id, material.project_id):
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)

    request.state.audit_target_type = "material"
    request.state.audit_target_id = str(material.id)
    request.state.audit_scope = f"project:{material.project_id}"
    request.state.audit_action = "material.classification.update"

    previous = material.classification
    decision = validate_adjustment(previous, body.classification, body.reason)
    material.classification = decision.classification

    if material.ragflow_doc_id and material.dataset_id:
        engine = get_engine_client(db=db, project_id=material.project_id)
        try:
            engine.update_document_metadata(
                material.dataset_id,
                material.ragflow_doc_id,
                material_metadata(material),
            )
        except EngineBusyError as exc:
            db.rollback()
            raise ApiError(ErrorCode.UPSTREAM_UNAVAILABLE, data=DEGRADED_DATA) from exc
        except EngineFailure as exc:
            db.rollback()
            raise_engine_api_error(exc)
        finally:
            if hasattr(engine, "close"):
                engine.close()

    request.state.audit_detail = classification_audit_detail(previous, decision)

    db.commit()
    bump_authz_version(material.project_id)
    return envelope(material_payload(db, material))


@router.get("/materials/{material_id}/parse-status")
def get_material_parse_status(
    material_id: int,
    db: DbSession,
    principal=require_function("material:view"),
) -> dict:
    material = db.get(Material, material_id)
    if material is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    ensure_material_visible(db, principal, material)

    snapshot = refresh_parse_status(db, material)
    return envelope(snapshot_payload(snapshot))


@router.post("/materials/{material_id}/reparse", status_code=202)
def retry_material_parse(
    material_id: int,
    request: Request,
    db: DbSession,
    principal=require_function("material:upload"),
) -> dict:
    material = db.get(Material, material_id)
    if material is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    ensure_material_visible(db, principal, material)
    if material.uploader_id != principal.user.id and not is_project_teacher(
        db, principal.user.id, material.project_id
    ):
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)

    request.state.audit_target_type = "material"
    request.state.audit_target_id = str(material.id)
    request.state.audit_scope = f"project:{material.project_id}"
    request.state.audit_action = "material.parse.retry"

    snapshot = reparse_material(db, material)
    request.state.audit_detail = json.dumps(
        {
            "retry_count": material.retry_count,
            "parse_status": material.parse_status.value,
            "engine_code": snapshot.engine_code,
        },
        ensure_ascii=False,
    )
    return envelope(snapshot_payload(snapshot))


@router.get("/projects/{project_id}/materials")
def list_project_materials(
    project_id: int,
    db: DbSession,
    principal=require_function("material:view"),
    page: int = 1,
    page_size: int = 10,
    material_type: str | None = Query(default=None, alias="type"),
    classification: str | None = None,
    parse_status: str | None = None,
) -> dict:
    return envelope(
        list_materials(
            db,
            principal,
            project_id,
            page=page,
            page_size=page_size,
            material_type=material_type,
            classification=classification,
            parse_status=parse_status,
        )
    )


@router.get("/materials")
def list_all_materials(
    db: DbSession,
    principal=require_function("material:view"),
    page: int = 1,
    page_size: int = 10,
    project_id: int | None = None,
    material_type: str | None = Query(default=None, alias="type"),
    classification: str | None = None,
    parse_status: str | None = None,
    keyword: str | None = None,
) -> dict:
    return envelope(
        list_materials_across_projects(
            db,
            principal,
            page=page,
            page_size=page_size,
            project_id=project_id,
            material_type=material_type,
            classification=classification,
            parse_status=parse_status,
            keyword=keyword,
        )
    )


@router.post("/projects/{project_id}/materials", status_code=201)
def upload_project_material(
    project_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
    db: DbSession,
    file: UploadFile = File(...),
    material_type: str = Form(..., alias="type"),
    title: str = Form(..., min_length=1, max_length=200),
    classification: str | None = Form(default=None),
    reason: str | None = Form(default=None),
    note: str | None = Form(default=None),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=64,
    ),
    principal=require_function("material:upload"),
) -> dict:
    del note
    material, decision, created = upload_material(
        db,
        principal,
        project_id,
        upload=file,
        material_type=material_type,
        title=title,
        classification=classification,
        reason=reason,
        idem_key=idempotency_key,
    )
    if created:
        background_tasks.add_task(ingest_material_job, material.id)
        bump_authz_version(material.project_id)
    request.state.audit_target_type = "material"
    request.state.audit_target_id = str(material.id)
    request.state.audit_scope = f"project:{project_id}"
    request.state.audit_action = "material.upload"
    request.state.audit_detail = classification_audit_detail(None, decision)
    return envelope(material_payload(db, material))


@router.get("/materials/download/{token}")
def download_material_file(
    token: str, db: DbSession, inline: bool = False
) -> FileResponse:
    material_id, version_no = parse_download_token(token)
    material = db.get(Material, material_id)
    if material is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    version = db.execute(
        select(MaterialVersion).where(
            MaterialVersion.material_id == material.id,
            MaterialVersion.version_no == version_no,
        )
    ).scalars().first()
    if version is None:
        if version_no != material.current_version:
            raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
        filename = material.filename
        storage_key = material.storage_key
        mime_type = material.mime_type
    else:
        filename = version.filename
        storage_key = version.storage_key
        mime_type = version.mime_type

    path = path_for_key(storage_key)
    if not path.is_file():
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    preview_type = (
        _PREVIEW_MEDIA_TYPES.get(Path(filename).suffix.lstrip(".").lower())
        if inline
        else None
    )
    if preview_type:
        return FileResponse(
            path,
            filename=filename,
            media_type=preview_type,
            content_disposition_type="inline",
            headers={"X-Content-Type-Options": "nosniff"},
        )
    return FileResponse(path, filename=filename, media_type=mime_type)


@router.get("/materials/{material_id}")
def get_material_detail(
    material_id: int,
    db: DbSession,
    principal=require_function("material:view"),
) -> dict:
    material = get_material(db, principal, material_id)
    return envelope(material_payload(db, material))


@router.get("/materials/{material_id}/versions")
def list_material_versions(
    material_id: int,
    db: DbSession,
    principal=require_function("material:view"),
) -> dict:
    return envelope(list_versions(db, principal, material_id))


@router.post("/materials/{material_id}/versions", status_code=201)
def upload_material_version(
    material_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
    db: DbSession,
    file: UploadFile = File(...),
    note: str | None = Form(default=None),
    principal=require_function("material:upload"),
) -> dict:
    del note
    material, version, old_doc_id, old_dataset_id = upload_version(
        db,
        principal,
        material_id,
        upload=file,
    )
    background_tasks.add_task(
        ingest_material_job,
        material.id,
        old_doc_id=old_doc_id,
        old_dataset_id=old_dataset_id,
    )
    bump_authz_version(material.project_id)
    request.state.audit_target_type = "material"
    request.state.audit_target_id = str(material.id)
    request.state.audit_scope = f"project:{material.project_id}"
    request.state.audit_action = "material.version.upload"
    request.state.audit_detail = json.dumps(
        {"version_no": version.version_no, "replaced_doc_id": old_doc_id},
        ensure_ascii=False,
    )
    return envelope(version_payload(db, version))


@router.get("/materials/{material_id}/download")
def download_material(
    material_id: int,
    request: Request,
    db: DbSession,
    principal=require_function("material:view"),
    version_no: int | None = None,
) -> dict:
    payload = download_payload(
        db,
        request,
        principal,
        material_id,
        version_no=version_no,
    )
    material = db.get(Material, material_id)
    write_audit(
        db,
        actor_id=principal.user.id,
        action="material.download",
        result=AuditResult.SUCCESS,
        request_id=get_request_id(),
        target_type="material",
        target_id=str(material_id),
        scope=f"project:{material.project_id}" if material is not None else None,
        ip=client_ip(request),
        detail=json.dumps({"version_no": version_no}, ensure_ascii=False),
    )
    return envelope(payload)


@router.get("/projects/{project_id}/readiness")
def get_project_readiness(
    project_id: int,
    db: DbSession,
    principal=require_function("material:view"),
) -> dict:
    return envelope(readiness(db, principal, project_id))