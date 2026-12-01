from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.db.enums import (
    Classification,
    MaterialType,
    ParseStatus,
    ProjectRole,
    ProjectStage,
    ProjectStatus,
)
from app.db.models import Material, Project, ProjectMember, User
from app.db.session import SessionLocal
from app.services.access import visible_document_ids


@pytest.fixture
def whitelist_data(client) -> dict[str, int]:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        student = db.execute(select(User).where(User.account == "student")).scalar_one()

        project = Project(
            name=f"FR16 白名单-{uuid.uuid4().hex[:8]}",
            description="document whitelist",
            stage=ProjectStage.MATERIAL,
            status=ProjectStatus.ACTIVE,
            owner_id=teacher.id,
        )
        other = Project(
            name=f"FR16 他人项目-{uuid.uuid4().hex[:8]}",
            description="foreign",
            stage=ProjectStage.MATERIAL,
            status=ProjectStatus.ACTIVE,
            owner_id=teacher.id,
        )
        db.add_all([project, other])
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

        def material(
            *,
            project_id: int,
            classification: Classification,
            uploader_id: int,
            filename: str,
            doc_id: str | None,
            parse_status: ParseStatus = ParseStatus.READY,
        ) -> Material:
            return Material(
                project_id=project_id,
                type=MaterialType.PROCESS,
                classification=classification,
                title=filename,
                uploader_id=uploader_id,
                storage_key=f"fr16/{filename}",
                filename=filename,
                size=10,
                parse_status=parse_status,
                ragflow_doc_id=doc_id,
            )

        materials = {
            "public": material(
                project_id=project.id,
                classification=Classification.PUBLIC,
                uploader_id=teacher.id,
                filename="public.md",
                doc_id="wl-public",
            ),
            "project": material(
                project_id=project.id,
                classification=Classification.PROJECT,
                uploader_id=teacher.id,
                filename="project.md",
                doc_id="wl-project",
            ),
            "teacher_restricted": material(
                project_id=project.id,
                classification=Classification.RESTRICTED,
                uploader_id=teacher.id,
                filename="teacher-restricted.md",
                doc_id="wl-teacher-restricted",
            ),
            "student_restricted": material(
                project_id=project.id,
                classification=Classification.RESTRICTED,
                uploader_id=student.id,
                filename="student-restricted.md",
                doc_id="wl-student-restricted",
            ),
            "parsing": material(
                project_id=project.id,
                classification=Classification.PUBLIC,
                uploader_id=teacher.id,
                filename="parsing.md",
                doc_id="wl-parsing",
                parse_status=ParseStatus.PARSING,
            ),
            "no_doc": material(
                project_id=project.id,
                classification=Classification.PUBLIC,
                uploader_id=teacher.id,
                filename="no-doc.md",
                doc_id=None,
            ),
            "foreign": material(
                project_id=other.id,
                classification=Classification.PUBLIC,
                uploader_id=teacher.id,
                filename="foreign.md",
                doc_id="wl-foreign",
            ),
        }
        db.add_all(list(materials.values()))
        db.commit()
        return {
            "project_id": project.id,
            "teacher_id": teacher.id,
            "student_id": student.id,
        }


def _visible(data: dict[str, int], roles: list[str], user_id: int) -> set[str]:
    with SessionLocal() as db:
        return set(
            visible_document_ids(
                db,
                project_id=data["project_id"],
                roles=roles,
                user_id=user_id,
            )
        )


def test_teacher_whitelist_contains_all_ready_documents(whitelist_data) -> None:
    assert _visible(whitelist_data, ["teacher"], whitelist_data["teacher_id"]) == {
        "wl-public",
        "wl-project",
        "wl-teacher-restricted",
        "wl-student-restricted",
    }


def test_student_whitelist_only_own_restricted(whitelist_data) -> None:
    assert _visible(whitelist_data, ["student"], whitelist_data["student_id"]) == {
        "wl-public",
        "wl-project",
        "wl-student-restricted",
    }


def test_principal_whitelist_excludes_restricted(whitelist_data) -> None:
    assert _visible(whitelist_data, ["principal"], 999) == {
        "wl-public",
        "wl-project",
    }


def test_multi_role_whitelist_takes_strictest_scope(whitelist_data) -> None:
    assert _visible(
        whitelist_data, ["teacher", "principal"], whitelist_data["teacher_id"]
    ) == {"wl-public", "wl-project"}
    assert _visible(
        whitelist_data, ["teacher", "student"], whitelist_data["teacher_id"]
    ) == {
        "wl-public",
        "wl-project",
        "wl-teacher-restricted",
    }
    assert _visible(
        whitelist_data, ["teacher", "student"], whitelist_data["student_id"]
    ) == {
        "wl-public",
        "wl-project",
        "wl-student-restricted",
    }


def test_whitelist_fails_closed_without_roles(whitelist_data) -> None:
    assert _visible(whitelist_data, [], whitelist_data["student_id"]) == set()
