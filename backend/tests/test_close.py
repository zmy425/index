from __future__ import annotations

import uuid

from sqlalchemy import select

from app.db.enums import MaterialType, ParseStatus, Classification
from app.db.models import AuditLog, Material, ProjectClose
from app.db.session import SessionLocal
from tests.conftest import auth_header, login


def _active_project(client) -> int:
    teacher = login(client, "teacher")
    dean = login(client, "dean")
    created = client.post(
        "/api/v1/projects",
        headers=auth_header(teacher),
        json={"name": f"结项-{uuid.uuid4().hex[:8]}", "description": "close flow"},
    )
    assert created.status_code == 201, created.text
    project_id = created.json()["data"]["id"]
    submitted = client.post(
        f"/api/v1/projects/{project_id}/submit",
        headers=auth_header(teacher),
    )
    assert submitted.status_code == 200, submitted.text
    approved = client.post(
        f"/api/v1/projects/{project_id}/approval",
        headers=auth_header(dean),
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["data"]["status"] == "active"
    return project_id


def _seed_material(project_id: int) -> int:
    with SessionLocal() as db:
        material = Material(
            project_id=project_id,
            type=MaterialType.REQUIREMENT,
            classification=Classification.PROJECT,
            title=f"结项材料-{uuid.uuid4().hex[:6]}",
            uploader_id=1,
            storage_key=f"close/{uuid.uuid4().hex}.md",
            filename="close.md",
            size=3,
            parse_status=ParseStatus.READY,
        )
        db.add(material)
        db.commit()
        db.refresh(material)
        return material.id


def test_close_apply_and_approve_archives_project(client) -> None:
    project_id = _active_project(client)
    teacher = login(client, "teacher")
    dean = login(client, "dean")
    material_id = _seed_material(project_id)

    applied = client.post(
        f"/api/v1/projects/{project_id}/close-apply",
        headers=auth_header(teacher),
        json={
            "result_summary": "完成全部建设目标",
            "package_material_ids": [material_id],
            "public_scope": "public",
        },
    )
    assert applied.status_code == 200, applied.text
    data = applied.json()["data"]
    assert data["status"] == "closing"
    assert data["stage"] == "closing"
    assert data["public_scope"] == "public"

    duplicate = client.post(
        f"/api/v1/projects/{project_id}/close-apply",
        headers=auth_header(teacher),
        json={"result_summary": "重复申请"},
    )
    assert duplicate.status_code == 409

    teacher_approve = client.post(
        f"/api/v1/projects/{project_id}/close-approval",
        headers=auth_header(teacher),
        json={"decision": "approve"},
    )
    assert teacher_approve.status_code == 403

    approved = client.post(
        f"/api/v1/projects/{project_id}/close-approval",
        headers=auth_header(dean),
        json={"decision": "approve", "comment": "同意结项"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["data"]["status"] == "archived"
    assert approved.json()["data"]["stage"] == "archived"

    with SessionLocal() as db:
        close = db.execute(
            select(ProjectClose).where(ProjectClose.project_id == project_id)
        ).scalar_one()
        assert close.status.value == "approved"
        assert close.package_material_ids == [material_id]
        actions = set(db.execute(select(AuditLog.action)).scalars())
        assert {"project.close.apply", "project.close.approval"} <= actions

    upload = client.post(
        f"/api/v1/projects/{project_id}/materials",
        headers=auth_header(teacher),
        data={"type": "requirement", "title": "归档后上传"},
        files={"file": ("late.txt", b"late", "text/plain")},
    )
    assert upload.status_code == 409


def test_close_reject_returns_to_active_and_allows_reapply(client) -> None:
    project_id = _active_project(client)
    teacher = login(client, "teacher")
    dean = login(client, "dean")

    first = client.post(
        f"/api/v1/projects/{project_id}/close-apply",
        headers=auth_header(teacher),
        json={"result_summary": "首次申请"},
    )
    assert first.status_code == 200

    rejected = client.post(
        f"/api/v1/projects/{project_id}/close-approval",
        headers=auth_header(dean),
        json={"decision": "reject", "comment": "材料包不完整"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["data"]["status"] == "active"
    assert rejected.json()["data"]["stage"] == "material"

    with SessionLocal() as db:
        close = db.execute(
            select(ProjectClose).where(ProjectClose.project_id == project_id)
        ).scalar_one()
        assert close.status.value == "rejected"

    again = client.post(
        f"/api/v1/projects/{project_id}/close-apply",
        headers=auth_header(teacher),
        json={"result_summary": "补充后再次申请"},
    )
    assert again.status_code == 200
    assert again.json()["data"]["status"] == "closing"


def test_close_apply_guards(client) -> None:
    teacher = login(client, "teacher")
    dean = login(client, "dean")
    student = login(client, "student")

    pending = client.post(
        "/api/v1/projects",
        headers=auth_header(teacher),
        json={"name": f"未立项-{uuid.uuid4().hex[:8]}", "description": "pending"},
    )
    pending_id = pending.json()["data"]["id"]
    not_active = client.post(
        f"/api/v1/projects/{pending_id}/close-apply",
        headers=auth_header(teacher),
        json={"result_summary": "提前结项"},
    )
    assert not_active.status_code == 409

    project_id = _active_project(client)
    student_apply = client.post(
        f"/api/v1/projects/{project_id}/close-apply",
        headers=auth_header(student),
        json={"result_summary": "学生申请"},
    )
    assert student_apply.status_code == 403

    other_project = _active_project(client)
    other_material = _seed_material(other_project)
    cross = client.post(
        f"/api/v1/projects/{project_id}/close-apply",
        headers=auth_header(teacher),
        json={"result_summary": "跨项目材料", "package_material_ids": [other_material]},
    )
    assert cross.status_code == 422

    no_close = client.post(
        f"/api/v1/projects/{project_id}/close-approval",
        headers=auth_header(dean),
        json={"decision": "approve"},
    )
    assert no_close.status_code == 409
