from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.core.authz import get_policy
from app.core.errors import ApiError, ErrorCode
from app.db.enums import (
    Classification,
    MaterialType,
    ProjectRole,
    ProjectStage,
    ProjectStatus,
)
from app.db.models import AuditLog, Material, Project, ProjectMember, User
from app.db.session import SessionLocal
from app.services.classification import (
    classification_audit_detail,
    resolve_upload_classification,
    validate_adjustment,
)
from tests.conftest import auth_header, login


def test_policy_declares_classification_manage() -> None:
    policy = get_policy()
    assert policy.strictest_level(["teacher"], "material.classification.manage") == "full"
    assert not policy.can(["principal"], "material.classification.manage")
    assert not policy.can(["student"], "material.classification.manage")


def test_upload_uses_type_default() -> None:
    assert resolve_upload_classification(MaterialType.REQUIREMENT).classification == Classification.PROJECT
    assert resolve_upload_classification(MaterialType.MINUTES).classification == Classification.PROJECT
    assert resolve_upload_classification(MaterialType.PROCESS).classification == Classification.RESTRICTED
    assert resolve_upload_classification(MaterialType.DELIVERABLE).classification == Classification.PUBLIC


def test_upload_explicit_classification_respects_escalation_rule() -> None:
    lowered = resolve_upload_classification(MaterialType.PROCESS, "project")
    assert lowered.classification == Classification.PROJECT
    assert not lowered.escalated

    with pytest.raises(ApiError) as exc:
        resolve_upload_classification(MaterialType.REQUIREMENT, "restricted")
    assert exc.value.code == ErrorCode.CLASSIFICATION_ESCALATION_REASON_REQUIRED

    raised = resolve_upload_classification(MaterialType.REQUIREMENT, "restricted", "含经费明细")
    assert raised.classification == Classification.RESTRICTED
    assert raised.escalated
    assert raised.reason == "含经费明细"


def test_upload_requires_classification_when_type_has_no_default() -> None:
    with pytest.raises(ApiError) as exc:
        resolve_upload_classification("unmapped_type")
    assert exc.value.code == ErrorCode.CLASSIFICATION_REQUIRED

    decided = resolve_upload_classification("unmapped_type", "project")
    assert decided.classification == Classification.PROJECT
    assert decided.baseline is None


def test_upload_rejects_invalid_classification() -> None:
    with pytest.raises(ApiError) as exc:
        resolve_upload_classification(MaterialType.REQUIREMENT, "secret")
    assert exc.value.code == ErrorCode.CLASSIFICATION_INVALID


def test_adjustment_escalation_and_downgrade_rules() -> None:
    with pytest.raises(ApiError) as exc:
        validate_adjustment("project", "restricted")
    assert exc.value.code == ErrorCode.CLASSIFICATION_ESCALATION_REASON_REQUIRED

    raised = validate_adjustment("project", "restricted", "涉人事")
    assert raised.escalated and raised.reason == "涉人事"

    lowered = validate_adjustment("restricted", "public")
    assert lowered.classification == Classification.PUBLIC
    assert not lowered.escalated


def test_audit_detail_contains_reason() -> None:
    decision = resolve_upload_classification(MaterialType.PROCESS, "restricted", "含人事")
    detail = json.loads(classification_audit_detail(decision.baseline, decision))
    assert detail == {
        "from": "restricted",
        "to": "restricted",
        "escalated": False,
    }

    decision = resolve_upload_classification(MaterialType.REQUIREMENT, "restricted", "含经费")
    detail = json.loads(classification_audit_detail(decision.baseline, decision))
    assert detail == {
        "from": "project",
        "to": "restricted",
        "escalated": True,
        "reason": "含经费",
    }


@pytest.fixture
def fr05_data() -> dict[str, int]:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        dean = db.execute(select(User).where(User.account == "dean")).scalar_one()

        project = Project(
            name="FR-05 测试项目",
            description="密级校验测试",
            stage=ProjectStage.MATERIAL,
            status=ProjectStatus.ACTIVE,
            owner_id=teacher.id,
        )
        db.add(project)
        db.flush()
        db.add(
            ProjectMember(
                project_id=project.id,
                user_id=teacher.id,
                role_in_project=ProjectRole.TEACHER,
            )
        )
        project_material = Material(
            project_id=project.id,
            type=MaterialType.REQUIREMENT,
            classification=Classification.PROJECT,
            title="需求说明",
            uploader_id=teacher.id,
            storage_key="fr05/requirement.md",
            filename="requirement.md",
            size=10,
        )
        restricted_material = Material(
            project_id=project.id,
            type=MaterialType.PROCESS,
            classification=Classification.RESTRICTED,
            title="内部设计稿",
            uploader_id=teacher.id,
            storage_key="fr05/design.md",
            filename="design.md",
            size=10,
        )
        db.add_all([project_material, restricted_material])
        db.commit()

        other_project = Project(
            name="FR-05 他人项目",
            description="用于越权测试",
            stage=ProjectStage.MATERIAL,
            status=ProjectStatus.ACTIVE,
            owner_id=dean.id,
        )
        db.add(other_project)
        db.flush()
        foreign_material = Material(
            project_id=other_project.id,
            type=MaterialType.REQUIREMENT,
            classification=Classification.PROJECT,
            title="他人需求",
            uploader_id=dean.id,
            storage_key="fr05/foreign.md",
            filename="foreign.md",
            size=10,
        )
        db.add(foreign_material)
        db.commit()

        return {
            "material_id": project_material.id,
            "restricted_material_id": restricted_material.id,
            "foreign_material_id": foreign_material.id,
        }


def patch_classification(client, token: str, material_id: int, payload: dict):
    return client.patch(
        f"/api/v1/materials/{material_id}/classification",
        headers=auth_header(token),
        json=payload,
    )


def test_teacher_escalation_requires_reason_then_writes_audit(client, fr05_data) -> None:
    token = login(client, "teacher")
    material_id = fr05_data["material_id"]

    denied = patch_classification(client, token, material_id, {"classification": "restricted"})
    assert denied.status_code == 400
    assert denied.json()["code"] == 40003

    response = patch_classification(
        client,
        token,
        material_id,
        {"classification": "restricted", "reason": "含经费明细"},
    )
    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["classification"] == "restricted"
    assert payload["id"] == material_id

    with SessionLocal() as db:
        row = db.execute(
            select(AuditLog)
            .where(
                AuditLog.target_id == str(material_id),
                AuditLog.action == "material.classification.escalate",
            )
            .order_by(AuditLog.id.desc())
        ).scalars().first()
        assert row is not None
        assert row.result.value == "success"
        assert row.scope == f"project:{payload['project_id']}"
        assert json.loads(row.detail) == {
            "from": "project",
            "to": "restricted",
            "escalated": True,
            "reason": "含经费明细",
        }


def test_teacher_downgrade_without_reason_allowed(client, fr05_data) -> None:
    token = login(client, "teacher")
    response = patch_classification(
        client,
        token,
        fr05_data["restricted_material_id"],
        {"classification": "public"},
    )
    assert response.status_code == 200
    assert response.json()["data"]["classification"] == "public"


def test_invalid_classification_rejected(client, fr05_data) -> None:
    token = login(client, "teacher")
    response = patch_classification(
        client,
        token,
        fr05_data["material_id"],
        {"classification": "secret"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == 40002


def test_student_and_principal_cannot_change_classification(client, fr05_data) -> None:
    for account in ("student", "dean"):
        token = login(client, account)
        response = patch_classification(
            client,
            token,
            fr05_data["material_id"],
            {"classification": "public"},
        )
        assert response.status_code == 403
        assert response.json()["code"] == 40300


def test_teacher_cannot_change_other_project_material(client, fr05_data) -> None:
    token = login(client, "teacher")
    response = patch_classification(
        client,
        token,
        fr05_data["foreign_material_id"],
        {"classification": "public"},
    )
    assert response.status_code == 404
    assert response.json()["code"] == 40400


def test_missing_material_is_hidden(client, fr05_data) -> None:
    token = login(client, "teacher")
    response = patch_classification(
        client,
        token,
        999999,
        {"classification": "public"},
    )
    assert response.status_code == 404
    assert response.json()["code"] == 40400