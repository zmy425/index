from __future__ import annotations

import json
from dataclasses import dataclass

from app.core.authz import get_policy
from app.core.errors import ApiError, ErrorCode
from app.db.enums import Classification, MaterialType

RESTRICTION_ORDER = {
    Classification.PUBLIC: 0,
    Classification.PROJECT: 1,
    Classification.RESTRICTED: 2,
}


@dataclass(frozen=True)
class ClassificationDecision:
    classification: Classification
    baseline: Classification | None
    escalated: bool
    reason: str | None


def _clean(reason: str | None) -> str | None:
    value = (reason or "").strip()
    return value or None


def _coerce(value: object) -> Classification:
    try:
        return value if isinstance(value, Classification) else Classification(str(value))
    except ValueError as exc:
        raise ApiError(ErrorCode.CLASSIFICATION_INVALID) from exc


def default_classification_for(material_type: str | MaterialType) -> Classification | None:
    key = material_type.value if isinstance(material_type, MaterialType) else str(material_type)
    raw = get_policy().classification().get("default_by_type", {}).get(key)
    return None if raw is None else _coerce(raw)


def resolve_upload_classification(
    material_type: str | MaterialType,
    submitted: str | None = None,
    reason: str | None = None,
) -> ClassificationDecision:
    """上传时的密级判定：缺省取类型默认值；上调必须给理由。"""
    baseline = default_classification_for(material_type)
    if not submitted:
        if baseline is None:
            raise ApiError(ErrorCode.CLASSIFICATION_REQUIRED)
        return ClassificationDecision(baseline, baseline, False, None)

    effective = _coerce(submitted)
    if baseline is None:
        return ClassificationDecision(effective, None, False, None)

    escalated = RESTRICTION_ORDER[effective] > RESTRICTION_ORDER[baseline]
    clean_reason = _clean(reason)
    if escalated and clean_reason is None:
        raise ApiError(ErrorCode.CLASSIFICATION_ESCALATION_REASON_REQUIRED)
    return ClassificationDecision(
        effective, baseline, escalated, clean_reason if escalated else None
    )


def validate_adjustment(
    current: str | Classification,
    target: str | Classification,
    reason: str | None = None,
) -> ClassificationDecision:
    """调整密级：只能上调受限程度；上调必须给理由，下调不强制。"""
    current_value = _coerce(current)
    target_value = _coerce(target)
    escalated = RESTRICTION_ORDER[target_value] > RESTRICTION_ORDER[current_value]
    clean_reason = _clean(reason)
    if escalated and clean_reason is None:
        raise ApiError(ErrorCode.CLASSIFICATION_ESCALATION_REASON_REQUIRED)
    return ClassificationDecision(
        target_value, current_value, escalated, clean_reason if escalated else None
    )


def classification_audit_detail(
    previous: Classification | None,
    decision: ClassificationDecision,
) -> str:
    payload: dict[str, object] = {
        "from": previous.value if previous is not None else None,
        "to": decision.classification.value,
        "escalated": decision.escalated,
    }
    if decision.reason:
        payload["reason"] = decision.reason
    return json.dumps(payload, ensure_ascii=False)