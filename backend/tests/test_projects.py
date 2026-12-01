from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.core.security import hash_password
from app.db.enums import ProjectRole
from app.db.models import DatasetMap, Project, ProjectMember, Role, User, UserRole
from app.db.session import SessionLocal
from tests.conftest import auth_header, login


@pytest.fixture
def project_users(client) -> dict[str, int]:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        student = db.execute(select(User).where(User.account == "student")).scalar_one()
        dean = db.execute(select(User).where(User.account == "dean")).scalar_one()
        return {"teacher": teacher.id, "student": student.id, "dean": dean.id}


def _create_project(client, token: str, *, member_ids: list[int] | None = None) -> dict:
    response = client.post(
        "/api/v1/projects",
        headers=auth_header(token),
        json={
            "name": f"P0 项目-{uuid.uuid4().hex[:8]}",
            "description": "P0 项目描述",
            "goals": "完成主流程",
            "member_ids": member_ids or [],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def test_teacher_project_lifecycle_and_role_visibility(client, project_users) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")

    project = _create_project(client, teacher, member_ids=[project_users["student"]])
    project_id = project["id"]
    assert project["status"] == "pending"
    assert project["stage"] == "initiation"
    assert project["owner"]["id"] == project_users["teacher"]
    assert project["my_role_in_project"] == "leader"
    assert project["member_count"] == 2

    teacher_list = client.get("/api/v1/projects", headers=auth_header(teacher))
    assert teacher_list.status_code == 200
    teacher_item = next(
        item for item in teacher_list.json()["data"]["items"] if item["id"] == project_id
    )
    assert teacher_item["my_role_in_project"] == "leader"

    student_list = client.get("/api/v1/projects", headers=auth_header(student))
    assert student_list.status_code == 200
    assert all(item["id"] != project_id for item in student_list.json()["data"]["items"])

    teacher_approve = client.post(
        f"/api/v1/projects/{project_id}/approval",
        headers=auth_header(teacher),
        json={"decision": "approve"},
    )
    assert teacher_approve.status_code == 403
    assert teacher_approve.json()["code"] == 40300

    approved = client.post(
        f"/api/v1/projects/{project_id}/approval",
        headers=auth_header(dean),
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["data"]["status"] == "active"
    assert approved.json()["data"]["stage"] == "material"
    assert approved.json()["data"]["approved_at"]

    with SessionLocal() as db:
        assert (
            db.execute(
                select(func.count())
                .select_from(DatasetMap)
                .where(DatasetMap.project_id == project_id)
            ).scalar_one()
            == 3
        )

    student_list = client.get("/api/v1/projects", headers=auth_header(student))
    student_item = next(
        item for item in student_list.json()["data"]["items"] if item["id"] == project_id
    )
    assert student_item["my_role_in_project"] == "student"

    dean_list = client.get("/api/v1/projects", headers=auth_header(dean))
    dean_item = next(
        item for item in dean_list.json()["data"]["items"] if item["id"] == project_id
    )
    assert dean_item["my_role_in_project"] is None

    detail = client.get(f"/api/v1/projects/{project_id}", headers=auth_header(student))
    assert detail.status_code == 200
    assert detail.json()["data"]["material_count"] == 0


def test_rejected_project_can_be_revised_and_resubmitted(client, project_users) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")

    project = _create_project(client, teacher, member_ids=[project_users["student"]])
    project_id = project["id"]

    missing_comment = client.post(
        f"/api/v1/projects/{project_id}/approval",
        headers=auth_header(dean),
        json={"decision": "reject"},
    )
    assert missing_comment.status_code == 422
    assert missing_comment.json()["code"] == 42200

    rejected = client.post(
        f"/api/v1/projects/{project_id}/approval",
        headers=auth_header(dean),
        json={"decision": "reject", "comment": "目标不清晰"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["data"]["status"] == "rejected"

    hidden = client.get(f"/api/v1/projects/{project_id}", headers=auth_header(student))
    assert hidden.status_code == 404
    assert hidden.json()["code"] == 40400

    revised = client.patch(
        f"/api/v1/projects/{project_id}",
        headers=auth_header(teacher),
        json={"goals": "补充量化目标"},
    )
    assert revised.status_code == 200, revised.text
    assert revised.json()["data"]["status"] == "pending"
    assert revised.json()["data"]["goals"] == "补充量化目标"

    second_revise = client.patch(
        f"/api/v1/projects/{project_id}",
        headers=auth_header(teacher),
        json={"goals": "再次修改"},
    )
    assert second_revise.status_code == 409
    assert second_revise.json()["code"] == 40901


def test_student_needs_existing_membership_to_create_project(client, project_users) -> None:
    with SessionLocal() as db:
        role = db.execute(select(Role).where(Role.code == "student")).scalar_one()
        user = User(
            name="未入组学生",
            account=f"student-{uuid.uuid4().hex[:8]}",
            pwd_hash=hash_password("Passw0rd!"),
        )
        db.add(user)
        db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        db.commit()
        account = user.account
        user_id = user.id

    token = login(client, account)
    blocked = client.post(
        "/api/v1/projects",
        headers=auth_header(token),
        json={"name": "学生独立申报", "description": "未入组"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["code"] == 40300

    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        project = Project(
            name=f"学生入组项目-{uuid.uuid4().hex[:8]}",
            description="membership",
            owner_id=teacher.id,
        )
        db.add(project)
        db.flush()
        db.add(
            ProjectMember(
                project_id=project.id,
                user_id=user_id,
                role_in_project=ProjectRole.STUDENT,
            )
        )
        db.commit()

    allowed = client.post(
        "/api/v1/projects",
        headers=auth_header(token),
        json={"name": "学生项目申报", "description": "已入组"},
    )
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["data"]["status"] == "pending"
    assert allowed.json()["data"]["my_role_in_project"] == "leader"
