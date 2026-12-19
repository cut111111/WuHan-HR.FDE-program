"""对象存储（RustFS，S3 兼容）。凭据只从 .env 的 S3_* 读取，不落日志。"""

from __future__ import annotations

import hashlib
from typing import BinaryIO

import boto3
from botocore.client import Config
from botocore.exceptions import BotoCoreError, ClientError

from .config import get_settings


class StorageError(RuntimeError):
    pass


class ObjectStorage:
    def __init__(self) -> None:
        settings = get_settings()
        self.bucket = settings.s3_bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    def ensure_bucket(self) -> None:
        try:
            self._client.head_bucket(Bucket=self.bucket)
        except ClientError:
            try:
                self._client.create_bucket(Bucket=self.bucket)
            except (ClientError, BotoCoreError) as exc:  # pragma: no cover - 需要真实存储
                raise StorageError("无法创建 bucket") from exc

    def put_bytes(self, key: str, data: bytes, content_type: str) -> str:
        sha = hashlib.sha256(data).hexdigest()
        try:
            self._client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
                Metadata={"sha256": sha},
            )
        except (ClientError, BotoCoreError) as exc:
            raise StorageError("上传对象失败") from exc
        return sha

    def get_bytes(self, key: str) -> bytes:
        try:
            resp = self._client.get_object(Bucket=self.bucket, Key=key)
            return resp["Body"].read()
        except (ClientError, BotoCoreError) as exc:
            raise StorageError("读取对象失败") from exc

    def presigned_url(self, key: str, expires_in: int = 300) -> str:
        try:
            return self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=expires_in,
            )
        except (ClientError, BotoCoreError) as exc:
            raise StorageError("生成下载链接失败") from exc

    def delete(self, key: str) -> None:
        try:
            self._client.delete_object(Bucket=self.bucket, Key=key)
        except (ClientError, BotoCoreError) as exc:
            raise StorageError("删除对象失败") from exc

    def health(self) -> str:
        try:
            self._client.head_bucket(Bucket=self.bucket)
            return "ok"
        except Exception as exc:  # noqa: BLE001 - 健康检查需要吞异常并给出原因类型
            return f"error:{type(exc).__name__}"


_storage: ObjectStorage | None = None


def get_storage() -> ObjectStorage:
    """FastAPI 依赖；测试中可覆盖为内存实现。"""
    global _storage
    if _storage is None:
        _storage = ObjectStorage()
    return _storage


def read_all(stream: BinaryIO) -> bytes:
    return stream.read()
