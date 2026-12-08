from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select

from app.core.time_utils import CST
from app.db.enums import AuditResult, Classification, MaterialType, ParseStatus
from app.db.models import AuditLog, Material, User
from app.db.session import SessionLocal
from tests.conftest import auth_header, login

CREATE_ACTION = "project.create"


def _user_ids() -> dict[str, int]:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        student = db.execute(select(User).where(User.account == "student")).scalar_one()
        dean = db.execute(select(User).where(User.account == "dean")).scalar_one()
        return {"teacher": teacher.id, "student": student.id, "dean": dean.id}


def _create_project(client, token: str) -> int:
    response = client.post(
        "/api/v1/projects",
        headers=auth_header(token),
        json={
            "name": f"审计项目-{uuid.uuid4().hex[:8]}",
            "description": "审计接口测试",
            "member_ids": [],
        },
    )
    assert response.status_code == 201, response.text
    project_id = response.json()["data"]["id"]
    submitted = client.post(
        f"/api/v1/projects/{project_id}/submit",
        headers=auth_header(token),
    )
    assert submitted.status_code == 200, submitted.text
    return project_id


def test_principal_can_query_audit_logs_with_filters(client) -> None:
    ids = _user_ids()
    teacher = login(client, "teacher")
    dean = login(client, "dean")
    _create_project(client, teacher)

    response = client.get(
        "/api/v1/audit-logs",
        headers=auth_header(dean),
        params={
            "page": 1,
            "page_size": 5,
            "actor_id": ids["teacher"],
            "action": CREATE_ACTION,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["page"] == 1
    assert data["page_size"] == 5
    assert data["total"] >= 1
    assert 1 <= len(data["items"]) <= 5
    for item in data["items"]:
        assert item["action"] == CREATE_ACTION
        assert item["result"] == "success"
        assert item["actor"] == {"id": ids["teacher"], "name": item["actor"]["name"]}
        assert item["created_at"].endswith("+08:00")

    now = datetime.now(CST)
    future = client.get(
        "/api/v1/audit-logs",
        headers=auth_header(dean),
        params={
            "actor_id": ids["teacher"],
            "action": CREATE_ACTION,
            "from": (now + timedelta(hours=1)).isoformat(),
            "to": (now + timedelta(hours=2)).isoformat(),
        },
    )
    assert future.status_code == 200, future.text
    assert future.json()["data"]["total"] == 0

    recent = client.get(
        "/api/v1/audit-logs",
        headers=auth_header(dean),
        params={
            "actor_id": ids["teacher"],
            "action": CREATE_ACTION,
            "from": (now - timedelta(hours=1)).isoformat(),
            "to": (now + timedelta(hours=1)).isoformat(),
        },
    )
    assert recent.json()["data"]["total"] >= 1


def test_audit_logs_pagination(client) -> None:
    ids = _user_ids()
    teacher = login(client, "teacher")
    dean = login(client, "dean")
    _create_project(client, teacher)
    _create_project(client, teacher)

    first = client.get(
        "/api/v1/audit-logs",
        headers=auth_header(dean),
        params={"page": 1, "page_size": 1, "actor_id": ids["teacher"], "action": CREATE_ACTION},
    ).json()["data"]
    second = client.get(
        "/api/v1/audit-logs",
        headers=auth_header(dean),
        params={"page": 2, "page_size": 1, "actor_id": ids["teacher"], "action": CREATE_ACTION},
    ).json()["data"]
    assert first["total"] >= 2
    assert len(first["items"]) == 1
    assert len(second["items"]) == 1
    assert first["items"][0]["id"] != second["items"][0]["id"]


def test_audit_logs_forbidden_for_teacher_and_student(client) -> None:
    _create_project(client, login(client, "teacher"))

    for account in ("teacher", "student"):
        response = client.get("/api/v1/audit-logs", headers=auth_header(login(client, account)))
        assert response.status_code == 403
        assert response.json()["code"] == 40300


def _latest_audit(action: str, target_id: str | None = None) -> AuditLog | None:
    with SessionLocal() as db:
        stmt = select(AuditLog).where(AuditLog.action == action)
        if target_id is not None:
            stmt = stmt.where(AuditLog.target_id == target_id)
        return db.execute(stmt.order_by(AuditLog.id.desc())).scalars().first()


def test_login_audited_success_and_failure(client) -> None:
    ids = _user_ids()
    login(client, "teacher")

    success = _latest_audit("auth.login", str(ids["teacher"]))
    assert success is not None
    assert success.actor_id == ids["teacher"]
    assert success.result == AuditResult.SUCCESS

    denied = client.post(
        "/api/v1/auth/login",
        json={"account": "teacher", "password": "wrong-password"},
    )
    assert denied.status_code == 401

    failed = _latest_audit("auth.login", str(ids["teacher"]))
    assert failed is not None
    assert failed.result == AuditResult.FAILED
    assert failed.actor_id == ids["teacher"]
    assert json.loads(failed.detail) == {"reason": "invalid_credentials"}


def test_material_download_and_classification_audited(client) -> None:
    ids = _user_ids()
    token = login(client, "teacher")
    project_id = _create_project(client, token)

    with SessionLocal() as db:
        material = Material(
            project_id=project_id,
            type=MaterialType.REQUIREMENT,
            classification=Classification.PROJECT,
            title="审计材料",
            uploader_id=ids["teacher"],
            storage_key="audit/sample.md",
            filename="sample.md",
            size=3,
            parse_status=ParseStatus.READY,
        )
        db.add(material)
        db.commit()
        material_id = material.id

    download = client.get(
        f"/api/v1/materials/{material_id}/download",
        headers=auth_header(token),
    )
    assert download.status_code == 200, download.text
    assert download.json()["data"]["url"]

    download_log = _latest_audit("material.download", str(material_id))
    assert download_log is not None
    assert download_log.actor_id == ids["teacher"]
    assert download_log.scope == f"project:{project_id}"
    assert download_log.result == AuditResult.SUCCESS

    patched = client.patch(
        f"/api/v1/materials/{material_id}/classification",
        headers=auth_header(token),
        json={"classification": "restricted", "reason": "含经费明细"},
    )
    assert patched.status_code == 200, patched.text

    classification_log = _latest_audit("material.classification.update", str(material_id))
    assert classification_log is not None
    assert json.loads(classification_log.detail)["escalated"] is True
    assert classification_log.scope == f"project:{project_id}"


def test_planning_and_analysis_audited(client) -> None:
    token = login(client, "teacher")
    project_id = _create_project(client, token)

    milestone = client.post(
        f"/api/v1/projects/{project_id}/milestones",
        headers=auth_header(token),
        json={"title": "审计里程碑", "due_date": "2026-12-31"},
    )
    assert milestone.status_code == 201, milestone.text
    milestone_id = milestone.json()["data"]["id"]
    assert _latest_audit("milestone.create", str(milestone_id)) is not None

    task = client.post(
        f"/api/v1/milestones/{milestone_id}/tasks",
        headers=auth_header(token),
        json={"title": "审计任务"},
    )
    assert task.status_code == 201, task.text
    task_id = task.json()["data"]["id"]
    assert _latest_audit("task.create", str(task_id)) is not None

    assert (
        client.patch(
            f"/api/v1/tasks/{task_id}",
            headers=auth_header(token),
            json={"status": "done"},
        ).status_code
        == 200
    )
    assert _latest_audit("task.update", str(task_id)) is not None

    assert (
        client.delete(f"/api/v1/tasks/{task_id}", headers=auth_header(token)).status_code
        == 204
    )
    delete_task_log = _latest_audit("task.delete", str(task_id))
    assert delete_task_log is not None
    assert delete_task_log.scope == f"project:{project_id}"

    assert (
        client.patch(
            f"/api/v1/milestones/{milestone_id}",
            headers=auth_header(token),
            json={"status": "in_progress"},
        ).status_code
        == 200
    )
    assert _latest_audit("milestone.update", str(milestone_id)) is not None

    assert (
        client.delete(
            f"/api/v1/milestones/{milestone_id}", headers=auth_header(token)
        ).status_code
        == 204
    )
    assert _latest_audit("milestone.delete", str(milestone_id)) is not None

    analysis = client.post(
        f"/api/v1/projects/{project_id}/analyses",
        headers=auth_header(token),
        json={"type": "progress"},
    )
    assert analysis.status_code == 202, analysis.text
    run_id = analysis.json()["data"]["id"]
    analysis_log = _latest_audit("analysis.create", str(run_id))
    assert analysis_log is not None
    assert analysis_log.scope == f"project:{project_id}"


def test_role_change_audit_records_before_after(client) -> None:
    ids = _user_ids()
    dean = login(client, "dean")

    response = client.put(
        f"/api/v1/admin/users/{ids['student']}/roles",
        headers=auth_header(dean),
        json={"roles": ["student"]},
    )
    assert response.status_code == 200, response.text

    row = _latest_audit("admin.user.roles.update", str(ids["student"]))
    assert row is not None
    assert row.actor_id == ids["dean"]
    detail = json.loads(row.detail)
    assert detail["roles_before"] == ["student"]
    assert detail["roles_after"] == ["student"]
