from __future__ import annotations

import base64
import hashlib
import hmac
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Request, UploadFile

from app.core.config import get_settings
from app.core.errors import ApiError, ErrorCode

CHUNK_SIZE = 1024 * 1024
ALLOWED_EXTENSIONS = {
    ".csv",
    ".doc",
    ".docx",
    ".md",
    ".pdf",
    ".ppt",
    ".pptx",
    ".txt",
    ".xls",
    ".xlsx",
}


@dataclass(frozen=True)
class StoredFile:
    storage_key: str
    filename: str
    size: int
    mime_type: str | None


def _root() -> Path:
    root = get_settings().storage_dir
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def path_for_key(storage_key: str) -> Path:
    root = _root()
    path = (root / storage_key).resolve()
    if path != root and root not in path.parents:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    return path


def _repair_mojibake(name: str) -> str:
    """还原被按 latin-1 解码的 UTF-8/GBK 文件名。

    部分客户端（curl、PowerShell）按系统代码页发 multipart 头，Starlette 会
    按 latin-1 解出乱码；这里把字符串还原成原始字节再试 UTF-8/GBK。已含中文的
    名字说明解码正常，直接放行。
    """
    if any("\u4e00" <= ch <= "\u9fff" for ch in name):
        return name
    try:
        raw = name.encode("latin-1")
    except UnicodeEncodeError:
        return name
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return name


def _safe_filename(filename: str | None) -> str:
    name = Path(_repair_mojibake(filename or "")).name.strip()
    return name[:255] or "upload.bin"


def save_upload(file: UploadFile, *, project_id: int) -> StoredFile:
    filename = _safe_filename(file.filename)
    suffix = Path(filename).suffix[:16].lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "不支持的文件类型")
    storage_key = f"materials/{project_id}/{uuid.uuid4().hex}{suffix}"
    path = path_for_key(storage_key)
    path.parent.mkdir(parents=True, exist_ok=True)

    limit = get_settings().max_upload_bytes
    size = 0
    try:
        with path.open("wb") as out:
            while True:
                chunk = file.file.read(CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise ApiError(
                        ErrorCode.VALIDATION_ERROR,
                        "文件大小超过限制",
                        http_status=413,
                    )
                out.write(chunk)
        if size == 0:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "上传文件为空")
    except Exception:
        path.unlink(missing_ok=True)
        raise

    return StoredFile(
        storage_key=storage_key,
        filename=filename,
        size=size,
        mime_type=file.content_type,
    )


def read_bytes(storage_key: str) -> bytes:
    return path_for_key(storage_key).read_bytes()


def _signing_secret() -> bytes:
    settings = get_settings()
    secret = settings.download_signing_secret or settings.jwt_secret
    return secret.encode("utf-8")


def sign_download_token(*, material_id: int, version_no: int, expires_at: int) -> str:
    payload = f"{material_id}:{version_no}:{expires_at}".encode("utf-8")
    signature = hmac.new(_signing_secret(), payload, hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(payload + b"." + signature.encode("ascii")).decode("ascii")


def parse_download_token(token: str) -> tuple[int, int]:
    try:
        decoded = base64.urlsafe_b64decode(token.encode("ascii"))
        payload, signature = decoded.rsplit(b".", 1)
        expected = hmac.new(_signing_secret(), payload, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature.decode("ascii"), expected):
            raise ValueError("bad signature")
        material_id, version_no, expires_at = payload.decode("utf-8").split(":")
        if int(expires_at) < int(time.time()):
            raise ValueError("expired")
        return int(material_id), int(version_no)
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED) from exc


def build_download_url(
    request: Request,
    *,
    material_id: int,
    version_no: int,
) -> dict:
    settings = get_settings()
    expires_at = int(time.time()) + settings.download_url_expire_seconds
    token = sign_download_token(
        material_id=material_id,
        version_no=version_no,
        expires_at=expires_at,
    )
    base = str(request.base_url).rstrip("/")
    url = f"{base}{settings.app_base_path}/materials/download/{token}"
    return {
        "url": url,
        "expires_at": datetime.fromtimestamp(expires_at, tz=timezone.utc).isoformat(),
    }
