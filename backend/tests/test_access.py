from __future__ import annotations

import pytest
from sqlalchemy import select

from app.api.deps import Principal
from app.core.errors import ApiError, ErrorCode
from app.db.enums import (
    Classification,
    MaterialType,
    ProjectRole,
    ProjectStage,
    ProjectStatus,
)
from app.db.models import Material, Project, ProjectMember, User
from app.db.session import SessionLocal
from app.services.access import (
    ensure_material_visible,
    is_project_member,
    is_project_teacher,
)


@pytest.fixture
def access_data(client) -> dict[str, int]:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        student = db.execute(select(User).where(User.account == "student")).scalar_one()
        dean = db.execute(select(User).where(User.account == "dean")).scalar_one()

        project = Project(
            name="W3 可见性测试项目",
            description="access matrix",
            stage=ProjectStage.MATERIAL,
            status=ProjectStatus.ACTIVE,
            owner_id=teacher.id,
        )
        db.add(project)
        db.flush()
        db.add_all(
            [
                ProjectMember(
                    project_id=project.id,
                    user_id=teacher.id,
                    role_in_project=ProjectRole.TEACHER,
                ),
                ProjectMember(
                    project_id=project.id,
                    user_id=student.id,
                    role_in_project=ProjectRole.STUDENT,
                ),
            ]
        )

        public_material = Material(
            project_id=project.id,
            type=MaterialType.DELIVERABLE,
            classification=Classification.PUBLIC,
            title="公开交付物",
            uploader_id=teacher.id,
            storage_key="w3/public.md",
            filename="public.md",
            size=10,
        )
        restricted_material = Material(
            project_id=project.id,
            type=MaterialType.PROCESS,
            classification=Classification.RESTRICTED,
            title="教师内部材料",
            uploader_id=teacher.id,
            storage_key="w3/restricted.md",
            filename="restricted.md",
            size=10,
        )
        student_material = Material(
            project_id=project.id,
            type=MaterialType.PROCESS,
            classification=Classification.RESTRICTED,
            title="学生自己的草稿",
            uploader_id=student.id,
            storage_key="w3/student.md",
            filename="student.md",
            size=10,
        )
        db.add_all([public_material, restricted_material, student_material])
        db.commit()

        foreign_project = Project(
            name="W3 他人项目",
            description="cross project",
            stage=ProjectStage.MATERIAL,
            status=ProjectStatus.ACTIVE,
            owner_id=dean.id,
        )
        db.add(foreign_project)
        db.flush()
        foreign_material = Material(
            project_id=foreign_project.id,
            type=MaterialType.DELIVERABLE,
            classification=Classification.PUBLIC,
            title="外项目公开材料",
            uploader_id=dean.id,
            storage_key="w3/foreign.md",
            filename="foreign.md",
            size=10,
        )
        db.add(foreign_material)
        db.commit()

        return {
            "project_id": project.id,
            "public_id": public_material.id,
            "restricted_id": restricted_material.id,
            "student_material_id": student_material.id,
            "foreign_project_id": foreign_project.id,
            "foreign_material_id": foreign_material.id,
            "teacher_id": teacher.id,
            "student_id": student.id,
            "dean_id": dean.id,
        }


def _principal(db, user_id: int, roles: list[str]) -> Principal:
    return Principal(user=db.get(User, user_id), roles=roles)


def _assert_hidden(db, principal: Principal, material_id: int) -> None:
    with pytest.raises(ApiError) as exc:
        ensure_material_visible(db, principal, db.get(Material, material_id))
    assert exc.value.code == ErrorCode.NOT_FOUND_OR_DENIED


def test_principal_sees_public_but_not_restricted(client, access_data) -> None:
    with SessionLocal() as db:
        principal = _principal(db, access_data["dean_id"], ["principal"])
        assert ensure_material_visible(db, principal, db.get(Material, access_data["public_id"]))
        _assert_hidden(db, principal, access_data["restricted_id"])


def test_teacher_member_sees_all_project_classifications(client, access_data) -> None:
    with SessionLocal() as db:
        principal = _principal(db, access_data["teacher_id"], ["teacher"])
        for key in ("public_id", "restricted_id"):
            assert ensure_material_visible(db, principal, db.get(Material, access_data[key]))


def test_student_member_only_sees_own_restricted(client, access_data) -> None:
    with SessionLocal() as db:
        principal = _principal(db, access_data["student_id"], ["student"])
        assert ensure_material_visible(db, principal, db.get(Material, access_data["public_id"]))
        assert ensure_material_visible(
            db, principal, db.get(Material, access_data["student_material_id"])
        )
        _assert_hidden(db, principal, access_data["restricted_id"])


def test_non_member_teacher_is_hidden_from_foreign_project(client, access_data) -> None:
    with SessionLocal() as db:
        principal = _principal(db, access_data["teacher_id"], ["teacher"])
        _assert_hidden(db, principal, access_data["foreign_material_id"])


def test_principal_can_cross_project_read(client, access_data) -> None:
    with SessionLocal() as db:
        principal = _principal(db, access_data["dean_id"], ["principal"])
        assert ensure_material_visible(
            db, principal, db.get(Material, access_data["foreign_material_id"])
        )


def test_multi_role_takes_stricter_classification(client, access_data) -> None:
    with SessionLocal() as db:
        principal = _principal(db, access_data["student_id"], ["teacher", "student"])
        assert ensure_material_visible(db, principal, db.get(Material, access_data["public_id"]))
        _assert_hidden(db, principal, access_data["restricted_id"])


def test_project_role_helpers(client, access_data) -> None:
    with SessionLocal() as db:
        assert is_project_member(db, access_data["teacher_id"], access_data["project_id"])
        assert is_project_member(db, access_data["student_id"], access_data["project_id"])
        assert not is_project_member(db, access_data["dean_id"], access_data["project_id"])

        assert is_project_teacher(db, access_data["teacher_id"], access_data["project_id"])
        assert not is_project_teacher(db, access_data["student_id"], access_data["project_id"])
        assert not is_project_teacher(db, access_data["dean_id"], access_data["project_id"])