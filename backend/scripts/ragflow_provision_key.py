from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402


def check(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        raise SystemExit(f"HTTP {response.status_code}: {response.text[:500]}")
    if response.status_code >= 400 or int(body.get("code", 0)) != 0:
        raise SystemExit(f"HTTP {response.status_code} code={body.get('code')}: {body.get('message')}")
    return body


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="通过 RagFlow 公开接口创建平台 API Key（不共享数据库）")
    parser.add_argument("--base-url", default=settings.ragflow_base_url)
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--nickname", default="kb-platform-service")
    parser.add_argument("--register", action="store_true", help="账号不存在时先注册")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON（含 tenant_id/beta）")
    args = parser.parse_args()

    with httpx.Client(base_url=args.base_url.rstrip("/"), timeout=30) as client:
        if args.register:
            response = client.post(
                "/api/v1/users",
                json={"email": args.email, "password": args.password, "nickname": args.nickname},
            )
            body = check(response)
            print(f"registered: {body.get('data', {}).get('id')}", file=sys.stderr)

        response = client.post(
            "/api/v1/auth/login",
            json={"email": args.email, "password": args.password},
        )
        check(response)
        user_token = response.headers.get("Authorization", "")
        if user_token.lower().startswith("bearer "):
            user_token = user_token[7:]
        if not user_token:
            cookie = response.cookies.get("ragflow_auth")
            if cookie:
                user_token = cookie
        if not user_token:
            raise SystemExit("login succeeded but no Authorization header/cookie was returned")

        response = client.post(
            "/api/v1/system/tokens",
            headers={"Authorization": f"Bearer {user_token}"},
            json={},
        )
        body = check(response)
        if args.json:
            print(json.dumps(body, ensure_ascii=False, indent=2))
        else:
            print(body["data"]["token"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
