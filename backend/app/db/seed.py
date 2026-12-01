from __future__ import annotations

import json
import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.models import Role, User, UserRole

ROLE_SEED = [
    ("principal", "院长"),
    ("teacher", "教师"),
    ("student", "学生/项目成员"),
]

USER_SEED = [
    ("dean", "院长演示账号", "principal"),
    ("teacher", "教师演示账号", "teacher"),
    ("student", "学生演示账号", "student"),
]


def seed_roles(db: Session) -> dict[str, Role]:
    result: dict[str, Role] = {}
    for code, name in ROLE_SEED:
        role = db.execute(select(Role).where(Role.code == code)).scalar_one_or_none()
        if role is None:
            role = Role(code=code, name=name)
            db.add(role)
            db.flush()
        result[code] = role
    return result


def seed_users(db: Session, password: str | None = None) -> list[tuple[str, str]]:
    password = password or os.getenv("SEED_PASSWORD", "Passw0rd!")
    roles = seed_roles(db)
    created: list[tuple[str, str]] = []
    for account, name, role_code in USER_SEED:
        user = db.execute(select(User).where(User.account == account)).scalar_one_or_none()
        if user is None:
            user = User(name=name, account=account, pwd_hash=hash_password(password))
            db.add(user)
            db.flush()
            created.append((account, password))
        existing = db.execute(
            select(UserRole).where(
                UserRole.user_id == user.id,
                UserRole.role_id == roles[role_code].id,
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(UserRole(user_id=user.id, role_id=roles[role_code].id))
    db.commit()
    return created


def dumps_report(created: list[tuple[str, str]]) -> str:
    return json.dumps(
        {
            "seeded_accounts": [{"account": account, "password": password} for account, password in created],
            "hint": "仅开发环境使用；首次登录后请修改密码",
        },
        ensure_ascii=False,
        indent=2,
    )
