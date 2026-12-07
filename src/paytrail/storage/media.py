"""Content-addressed media store. A file's key is its sha256; nothing is ever overwritten."""

from __future__ import annotations

import hashlib
import mimetypes
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from paytrail.settings import get_settings


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def guess_kind(name_or_mime: str) -> tuple[str, str]:
    mime = name_or_mime if "/" in name_or_mime else (mimetypes.guess_type(name_or_mime)[0] or "")
    if mime.startswith("image/"):
        return "photo", mime
    if mime.startswith("audio/") or name_or_mime.endswith((".ogg", ".opus", ".wav", ".m4a")):
        return "voice", mime or "audio/ogg"
    if mime == "application/pdf":
        return "pdf", mime
    if mime == "application/json":
        return "json", mime
    return "text", mime or "text/plain"


class MediaStore(Protocol):
    def put(self, data: bytes, suffix: str = "") -> str: ...
    def get(self, key: str) -> bytes: ...


class LocalStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root / key[:2] / key

    def put(self, data: bytes, suffix: str = "") -> str:
        key = sha256(data) + suffix
        path = self._path(key)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return key

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()


class S3Store:  # pragma: no cover - needs MinIO/S3
    def __init__(self) -> None:
        import boto3

        s = get_settings()
        self.bucket = s.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=s.s3_endpoint_url,
            aws_access_key_id=s.s3_access_key,
            aws_secret_access_key=s.s3_secret_key,
        )
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except Exception:
            self.client.create_bucket(Bucket=self.bucket)

    def put(self, data: bytes, suffix: str = "") -> str:
        key = sha256(data) + suffix
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ServerSideEncryption="AES256")
        return key

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()


@lru_cache
def get_store() -> MediaStore:
    s = get_settings()
    return S3Store() if s.media_backend == "s3" else LocalStore(s.media_dir)
