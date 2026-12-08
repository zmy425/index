from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.core.security import hash_password
from app.db.enums import ProjectRole
from app.db.models import AuditLog, DatasetMap, Project, ProjectMember, Role, User, UserRole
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


def _submit_project(client, token: str, project_id: int) -> dict:
    response = client.post(
        f"/api/v1/projects/{project_id}/submit",
        headers=auth_header(token),
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_teacher_project_lifecycle_and_role_visibility(client, project_users) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")

    project = _create_project(client, teacher, member_ids=[project_users["student"]])
    project_id = project["id"]
    assert project["status"] == "draft"
    assert project["stage"] == "initiation"
    assert project["owner"]["id"] == project_users["teacher"]
    assert project["my_role_in_project"] == "leader"
    assert project["member_count"] == 2
    assert project["created_at"].endswith("+08:00")

    submitted = _submit_project(client, teacher, project_id)
    assert submitted["status"] == "pending"
    assert submitted["stage"] == "initiation"

    with SessionLocal() as db:
        assert (
            db.execute(
                select(AuditLog).where(
                    AuditLog.action == "project.submit",
                    AuditLog.target_id == str(project_id),
                )
            ).first()
            is not None
        )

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
    assert approved.json()["data"]["approved_at"].endswith("+08:00")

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
    _submit_project(client, teacher, project_id)

    missing_comment = client.post(
        f"/api/v1/projects/{project_id}/approval",
        headers=auth_header(dean),
        json={"decision": "reject"},
    )
    assert missing_comment.status_code == 400
    assert missing_comment.json()["code"] == 40001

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
    assert revised.json()["data"]["status"] == "rejected"
    assert revised.json()["data"]["goals"] == "补充量化目标"

    second_revise = client.patch(
        f"/api/v1/projects/{project_id}",
        headers=auth_header(teacher),
        json={"goals": "再次修改"},
    )
    assert second_revise.status_code == 200, second_revise.text

    resubmitted = _submit_project(client, teacher, project_id)
    assert resubmitted["status"] == "pending"

    duplicate_submit = client.post(
        f"/api/v1/projects/{project_id}/submit",
        headers=auth_header(teacher),
    )
    assert duplicate_submit.status_code == 409
    assert duplicate_submit.json()["code"] == 40901


def test_create_project_persists_teacher_mentor(client, project_users) -> None:
    with SessionLocal() as db:
        role = db.execute(select(Role).where(Role.code == "teacher")).scalar_one()
        mentor = User(
            name="指导教师",
            account=f"mentor-{uuid.uuid4().hex[:8]}",
            pwd_hash=hash_password("Passw0rd!"),
        )
        db.add(mentor)
        db.flush()
        db.add(UserRole(user_id=mentor.id, role_id=role.id))
        db.commit()
        mentor_id = mentor.id
        mentor_account = mentor.account

    teacher = login(client, "teacher")
    response = client.post(
        "/api/v1/projects",
        headers=auth_header(teacher),
        json={
            "name": f"导师项目-{uuid.uuid4().hex[:8]}",
            "description": "带指导教师字段",
            "mentor_id": mentor_id,
        },
    )
    assert response.status_code == 201, response.text
    project = response.json()["data"]
    assert project["status"] == "draft"
    assert project["mentor_id"] == mentor_id
    assert project["member_count"] == 2

    detail = client.get(
        f"/api/v1/projects/{project['id']}",
        headers=auth_header(teacher),
    )
    assert detail.status_code == 200
    assert detail.json()["data"]["mentor_id"] == mentor_id

    mentor_token = login(client, mentor_account)
    mentor_detail = client.get(
        f"/api/v1/projects/{project['id']}",
        headers=auth_header(mentor_token),
    )
    assert mentor_detail.status_code == 200

    invalid = client.post(
        "/api/v1/projects",
        headers=auth_header(teacher),
        json={
            "name": f"错误导师-{uuid.uuid4().hex[:8]}",
            "description": "mentor 不是教师",
            "mentor_id": project_users["student"],
        },
    )
    assert invalid.status_code == 422, invalid.text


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
    assert allowed.status_code == 422, allowed.text
    assert allowed.json()["data"]["errors"][0]["field"] == "mentor_id"

    with_mentor = client.post(
        "/api/v1/projects",
        headers=auth_header(token),
        json={
            "name": "学生项目申报",
            "description": "已入组",
            "mentor_id": teacher.id,
        },
    )
    assert with_mentor.status_code == 201, with_mentor.text
    assert with_mentor.json()["data"]["status"] == "draft"
    assert with_mentor.json()["data"]["my_role_in_project"] == "leader"


def test_student_draft_is_submitted_by_mentor(client, project_users) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")

    # 教师项目让该学生成为有效成员，学生才具备发起立项的资格
    base = _create_project(client, teacher, member_ids=[project_users["student"]])
    assert base["status"] == "draft"

    created = client.post(
        "/api/v1/projects",
        headers=auth_header(student),
        json={
            "name": f"学生草稿-{uuid.uuid4().hex[:8]}",
            "description": "学生发起，导师提交",
            "mentor_id": project_users["teacher"],
        },
    )
    assert created.status_code == 201, created.text
    project_id = created.json()["data"]["id"]
    assert created.json()["data"]["status"] == "draft"

    own_submit = client.post(
        f"/api/v1/projects/{project_id}/submit",
        headers=auth_header(student),
    )
    assert own_submit.status_code == 403
    assert own_submit.json()["code"] == 40300

    dean_submit = client.post(
        f"/api/v1/projects/{project_id}/submit",
        headers=auth_header(dean),
    )
    assert dean_submit.status_code == 403

    mentor_submit = client.post(
        f"/api/v1/projects/{project_id}/submit",
        headers=auth_header(teacher),
    )
    assert mentor_submit.status_code == 200, mentor_submit.text
    assert mentor_submit.json()["data"]["status"] == "pending"

    approved = client.post(
        f"/api/v1/projects/{project_id}/approval",
        headers=auth_header(dean),
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["data"]["status"] == "active"


def test_teachers_endpoint_for_mentor_selection(client, project_users) -> None:
    student = login(client, "student")
    response = client.get("/api/v1/teachers", headers=auth_header(student))
    assert response.status_code == 200, response.text
    teachers = response.json()["data"]
    assert any(item["id"] == project_users["teacher"] for item in teachers)
    assert all("teacher" in item["roles"] for item in teachers)
    assert all("pwd_hash" not in item for item in teachers)

    unauthenticated = client.get("/api/v1/teachers")
    assert unauthenticated.status_code == 401
