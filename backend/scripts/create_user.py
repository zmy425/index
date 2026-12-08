"""创建平台账号并分配全局角色。

用法（在 backend 目录下）：
  python scripts/create_user.py --account zhangsan --name 张三 --role student
  python scripts/create_user.py --account lisi --name 李四 --role teacher --role student
  python scripts/create_user.py --account wangwu --name 王五 --role student --password 'S3cret!'

角色可选 principal / teacher / student，可重复传入多个。
未传 --password 时使用环境变量 SEED_PASSWORD，默认 Passw0rd!。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.core.security import hash_password
from app.db.enums import UserStatus
from app.db.models import Role, User, UserRole
from app.db.session import SessionLocal

ROLE_CHOICES = ("principal", "teacher", "student")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="创建平台账号并分配全局角色")
    parser.add_argument("--account", required=True, help="登录账号（唯一）")
    parser.add_argument("--name", required=True, help="显示姓名")
    parser.add_argument(
        "--role",
        action="append",
        dest="roles",
        choices=ROLE_CHOICES,
        required=True,
        help="全局角色，可重复传入",
    )
    parser.add_argument("--password", default=None, help="登录密码；缺省读 SEED_PASSWORD 或 Passw0rd!")
    parser.add_argument(
        "--status",
        choices=("active", "disabled"),
        default="active",
        help="账号状态，默认 active",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    account = args.account.strip()
    name = args.name.strip()
    if not account or not name:
        raise SystemExit("--account 与 --name 不能为空")

    password = args.password or os.getenv("SEED_PASSWORD", "Passw0rd!")
    roles = list(dict.fromkeys(args.roles))

    try:
        with SessionLocal() as db:
            if db.execute(select(User).where(User.account == account)).scalar_one_or_none():
                raise SystemExit(f"账号已存在：{account}")

            role_map = {
                role.code: role for role in db.execute(select(Role)).scalars().all()
            }
            missing = [code for code in roles if code not in role_map]
            if missing:
                raise SystemExit(
                    f"角色不存在：{', '.join(missing)}；请先执行 python scripts/init_db.py"
                )

            user = User(
                name=name,
                account=account,
                pwd_hash=hash_password(password),
                status=UserStatus(args.status),
            )
            db.add(user)
            db.flush()
            for code in roles:
                db.add(UserRole(user_id=user.id, role_id=role_map[code].id))
            db.commit()

            print(f"已创建账号：{user.account}（{user.name}），id={user.id}")
            print(f"角色：{', '.join(roles)}；状态：{args.status}")
            if args.password or os.getenv("SEED_PASSWORD"):
                print("密码：使用传入值 / SEED_PASSWORD")
            else:
                print("密码：Passw0rd!（默认值）")
    except OperationalError as exc:
        raise SystemExit("数据库未初始化或连接失败；请先执行 python scripts/init_db.py") from exc


if __name__ == "__main__":
    main()
