from __future__ import annotations

from app.core.authz import get_policy


def test_matrix_values() -> None:
    policy = get_policy()
    assert policy.strictest_level(["principal"], "project:create") == "none"
    assert policy.strictest_level(["teacher"], "project:create") == "full"
    assert policy.strictest_level(["student"], "project:create") == "limited"
    assert policy.strictest_level(["principal"], "material:edit") == "limited"
    assert policy.strictest_level(["student"], "material:upload") == "full"
    assert policy.strictest_level(["student"], "analysis:run") == "limited"
    assert policy.strictest_level(["principal"], "audit:view") == "full"
    assert policy.strictest_level(["teacher"], "project:archive") == "full"
    assert policy.strictest_level(["teacher"], "project:approve") == "none"


def test_multi_role_takes_stricter() -> None:
    policy = get_policy()
    assert policy.strictest_level(["teacher", "student"], "material:edit") == "none"
    assert policy.strictest_level(["principal", "teacher"], "project:approve") == "none"


def test_restricted_visibility() -> None:
    policy = get_policy()
    assert policy.classification_visible(["teacher"], "restricted")
    assert not policy.classification_visible(["student"], "restricted")
    assert policy.classification_visible(["student"], "restricted", is_uploader=True)
    assert not policy.classification_visible(["principal"], "restricted")
    assert policy.classification_visible(["student"], "public")
