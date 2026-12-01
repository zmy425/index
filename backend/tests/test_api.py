from __future__ import annotations

from app.core.authz import get_policy
from tests.conftest import auth_header, login


def test_login_and_me(client) -> None:
    token = login(client, "teacher")
    response = client.get("/api/v1/auth/me", headers=auth_header(token))
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 0
    assert body["data"]["account"] == "teacher"
    assert body["data"]["roles"] == ["teacher"]
    assert body["data"]["permissions_version"] == get_policy().version


def test_login_rejects_bad_password(client) -> None:
    response = client.post("/api/v1/auth/login", json={"account": "teacher", "password": "bad"})
    assert response.status_code == 401
    assert response.json()["code"] == 40100


def test_permissions_requires_auth(client) -> None:
    response = client.get("/api/v1/admin/permissions")
    assert response.status_code == 401
    assert response.json()["code"] == 40100


def test_permissions_shared_source(client) -> None:
    token = login(client, "student")
    response = client.get("/api/v1/admin/permissions", headers=auth_header(token))
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["version"] == get_policy().version
    codes = {item["code"] for item in data["functions"]}
    assert "material.edit_archive" in codes
    assert "admin.users.manage" in codes


def test_student_cannot_admin(client) -> None:
    token = login(client, "student")
    response = client.get("/api/v1/admin/users", headers=auth_header(token))
    assert response.status_code == 403
    assert response.json()["code"] == 40300


def test_principal_can_list_users_and_update_roles(client) -> None:
    token = login(client, "dean")
    headers = auth_header(token)

    response = client.get("/api/v1/admin/users", headers=headers)
    assert response.status_code == 200
    users = response.json()["data"]["items"]
    student = next(item for item in users if item["account"] == "student")

    response = client.put(
        f"/api/v1/admin/users/{student['id']}/roles",
        headers=headers,
        json={"roles": ["teacher"]},
    )
    assert response.status_code == 200
    assert response.json()["data"]["roles"] == ["teacher"]

    response = client.put(
        f"/api/v1/admin/users/{student['id']}/roles",
        headers=headers,
        json={"roles": ["student"]},
    )
    assert response.status_code == 200
    assert response.json()["data"]["roles"] == ["student"]


def test_unknown_role_rejected(client) -> None:
    token = login(client, "dean")
    headers = auth_header(token)
    users = client.get("/api/v1/admin/users", headers=headers).json()["data"]["items"]
    student = next(item for item in users if item["account"] == "student")
    response = client.put(
        f"/api/v1/admin/users/{student['id']}/roles",
        headers=headers,
        json={"roles": ["superuser"]},
    )
    assert response.status_code == 422
    assert response.json()["code"] == 42200
