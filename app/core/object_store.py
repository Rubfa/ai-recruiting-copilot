"""对象存储抽象：MinIO（S3 兼容）为生产路线，本地目录为显式回退（M1 不接真实 MinIO）。

不静默回退：``build_object_store`` 返回 ``ObjectStoreInfo``，显式记录
``backend=local|minio``、``fallback`` 与 ``fallback_reason``，并在日志中打印；
写入按内容 sha256 幂等（同 key 同内容不重写）。
"""
from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

# MinIO 客户端构造期网络调用的有界默认值：连接/读取 2 秒、最多重试 1 次。
# 目的：配置了 MinIO 但服务不可达时快速显式回退本地，不允许默认 300s×5 次重试拖死启动/测试。
DEFAULT_MINIO_CONNECT_TIMEOUT = 2.0
DEFAULT_MINIO_READ_TIMEOUT = 2.0
DEFAULT_MINIO_MAX_ATTEMPTS = 1


def _bounded_http_client(
    connect_timeout: float, read_timeout: float, max_attempts: int
) -> "object":
    """构造带显式超时与重试上限的 urllib3 PoolManager（供 Minio 客户端注入）。"""
    import urllib3

    retries = urllib3.Retry(
        total=max_attempts,
        connect=max_attempts,
        read=max_attempts,
        redirect=0,
        status=0,
        backoff_factor=0.0,
        raise_on_status=False,
    )
    return urllib3.PoolManager(
        timeout=urllib3.Timeout(connect=connect_timeout, read=read_timeout),
        retries=retries,
        maxsize=4,
    )


class ObjectStoreError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class StoredObject:
    key: str
    sha256: str
    size: int
    backend: str
    idempotent: bool = False
    fallback: bool = False
    fallback_reason: str = ""
    path: str = ""


@runtime_checkable
class ObjectStore(Protocol):
    backend: str

    def put(self, key: str, data: bytes) -> StoredObject: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> bool: ...


def _validate_key(key: str) -> str:
    """对象 key 必须是相对路径（禁止绝对路径、..、反斜杠、控制字符）。"""
    if not isinstance(key, str) or not key.strip():
        raise ObjectStoreError("INVALID_OBJECT_KEY", "对象 key 不能为空")
    k = key.replace("\\", "/")
    parts = k.split("/")
    if k.startswith("/") or k.startswith("~") or ":" in parts[0] or "\x00" in k:
        raise ObjectStoreError("INVALID_OBJECT_KEY", f"对象 key 必须是相对路径: {key!r}")
    if any(p in ("", ".", "..") for p in parts):
        raise ObjectStoreError("INVALID_OBJECT_KEY", f"对象 key 非法: {key!r}")
    return "/".join(parts)


class LocalObjectStore:
    """本地目录对象存储（M1 默认回退实现）：raw/{sha}/parsed/{doc_id}.md 均可。"""

    backend = "local"

    def __init__(self, root: str | Path, *, fallback_reason: str = "本地回退存储") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.fallback = True
        self.fallback_reason = fallback_reason

    def _path(self, key: str) -> Path:
        k = _validate_key(key)
        p = (self.root / k).resolve()
        root = self.root.resolve()
        if root not in p.parents and p != root:
            raise ObjectStoreError("INVALID_OBJECT_KEY", f"对象 key 越界: {key!r}")
        return p

    def put(self, key: str, data: bytes) -> StoredObject:
        if not isinstance(data, (bytes, bytearray)):
            raise ObjectStoreError("INVALID_OBJECT_DATA", "对象内容必须是 bytes")
        raw = bytes(data)
        sha = hashlib.sha256(raw).hexdigest()
        p = self._path(key)
        idempotent = False
        if p.is_file():
            existing = p.read_bytes()
            if hashlib.sha256(existing).hexdigest() == sha:
                idempotent = True
            else:
                self._atomic_write(p, raw)
        else:
            self._atomic_write(p, raw)
        return StoredObject(
            key=_validate_key(key),
            sha256=sha,
            size=len(raw),
            backend=self.backend,
            idempotent=idempotent,
            fallback=True,
            fallback_reason=self.fallback_reason,
            path=str(p),
        )

    @staticmethod
    def _atomic_write(p: Path, raw: bytes) -> None:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".tmp-{os.getpid()}")
        tmp.write_bytes(raw)
        os.replace(tmp, p)

    def get(self, key: str) -> bytes:
        p = self._path(key)
        if not p.is_file():
            raise ObjectStoreError("OBJECT_NOT_FOUND", f"对象不存在: {key}")
        return p.read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> bool:
        p = self._path(key)
        if p.is_file():
            p.unlink()
            return True
        return False


class MinioObjectStore:
    """MinIO（S3 兼容）对象存储；依赖 minio 客户端（未安装时构造期显式失败）。"""

    backend = "minio"

    def __init__(
        self,
        *,
        endpoint: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        secure: bool = False,
        connect_timeout: float = DEFAULT_MINIO_CONNECT_TIMEOUT,
        read_timeout: float = DEFAULT_MINIO_READ_TIMEOUT,
        max_attempts: int = DEFAULT_MINIO_MAX_ATTEMPTS,
        client: Any | None = None,
    ) -> None:
        """构造 MinIO 客户端；``client`` 可注入假客户端用于隔离网络的单测。

        非注入路径使用显式 connect/read timeout 与重试上限（默认 2s/2s/1 次），
        避免 Minio 默认 300s 超时 + 5 次重试导致不可达时长时间阻塞。
        """
        if client is not None:
            self._client = client
        else:
            try:
                from minio import Minio  # type: ignore[import-not-found]
            except Exception as exc:  # noqa: BLE001
                raise ObjectStoreError(
                    "MINIO_CLIENT_UNAVAILABLE",
                    f"未安装 minio 客户端，无法连接 MinIO: {type(exc).__name__}",
                ) from exc
            if connect_timeout <= 0 or read_timeout <= 0:
                raise ObjectStoreError("INVALID_MINIO_TIMEOUT", "MinIO connect/read 超时必须大于 0")
            attempts = max(0, int(max_attempts))
            self._http = _bounded_http_client(connect_timeout, read_timeout, attempts)
            self._client = Minio(
                endpoint,
                access_key=access_key,
                secret_key=secret_key,
                secure=secure,
                http_client=self._http,
            )
        self.bucket = bucket
        self.fallback = False
        self.fallback_reason = ""
        if not self._client.bucket_exists(bucket):
            self._client.make_bucket(bucket)

    def put(self, key: str, data: bytes) -> StoredObject:
        import io

        if not isinstance(data, (bytes, bytearray)):
            raise ObjectStoreError("INVALID_OBJECT_DATA", "对象内容必须是 bytes")
        raw = bytes(data)
        k = _validate_key(key)
        sha = hashlib.sha256(raw).hexdigest()
        idempotent = False
        try:
            stat = self._client.stat_object(self.bucket, k)
            if getattr(stat, "size", None) == len(raw):
                existing = self._client.get_object(self.bucket, k)
                try:
                    if hashlib.sha256(existing.read()).hexdigest() == sha:
                        idempotent = True
                finally:
                    existing.close()
                    existing.release_conn()
        except Exception:  # noqa: BLE001 - 对象不存在时继续上传
            idempotent = False
        if not idempotent:
            self._client.put_object(self.bucket, k, io.BytesIO(raw), length=len(raw))
        return StoredObject(
            key=k, sha256=sha, size=len(raw), backend=self.backend, idempotent=idempotent
        )

    def get(self, key: str) -> bytes:
        k = _validate_key(key)
        try:
            resp = self._client.get_object(self.bucket, k)
            try:
                return resp.read()
            finally:
                resp.close()
                resp.release_conn()
        except Exception as exc:  # noqa: BLE001
            raise ObjectStoreError("OBJECT_NOT_FOUND", f"读取 MinIO 对象失败: {k}: {type(exc).__name__}") from exc

    def exists(self, key: str) -> bool:
        try:
            self._client.stat_object(self.bucket, _validate_key(key))
            return True
        except Exception:  # noqa: BLE001
            return False

    def delete(self, key: str) -> bool:
        k = _validate_key(key)
        try:
            self._client.remove_object(self.bucket, k)
            return True
        except Exception:  # noqa: BLE001
            return False


@dataclass(frozen=True)
class ObjectStoreInfo:
    backend: str
    fallback: bool
    fallback_reason: str = ""


def build_object_store(
    local_dir: str | Path,
    *,
    minio_endpoint: str | None = None,
    minio_access_key: str | None = None,
    minio_secret_key: str | None = None,
    minio_bucket: str = "recruit",
    minio_secure: bool = False,
    connect_timeout: float = DEFAULT_MINIO_CONNECT_TIMEOUT,
    read_timeout: float = DEFAULT_MINIO_READ_TIMEOUT,
    max_attempts: int = DEFAULT_MINIO_MAX_ATTEMPTS,
) -> tuple[ObjectStore, ObjectStoreInfo]:
    """构造对象存储：配置齐全且客户端可用→MinIO；否则显式回退本地目录并记录原因。"""
    configured = bool(minio_endpoint and minio_access_key and minio_secret_key)
    if not configured:
        # 回退原因只描述缺失类别，不透出具体凭据类环境变量名（响应/日志可安全展示）。
        reason = "未配置 MinIO 端点或凭据，使用本地文件回退（fallback）"
        logger.warning("object_store backend=local fallback=true reason=%s", reason)
        return LocalObjectStore(local_dir, fallback_reason=reason), ObjectStoreInfo(
            backend="local", fallback=True, fallback_reason=reason
        )
    try:
        store = MinioObjectStore(
            endpoint=minio_endpoint or "",
            access_key=minio_access_key or "",
            secret_key=minio_secret_key or "",
            bucket=minio_bucket,
            secure=minio_secure,
            connect_timeout=connect_timeout,
            read_timeout=read_timeout,
            max_attempts=max_attempts,
        )
        logger.info("object_store backend=minio fallback=false bucket=%s", minio_bucket)
        return store, ObjectStoreInfo(backend="minio", fallback=False)
    except Exception as exc:  # noqa: BLE001 - 显式回退并记录原因，不静默
        reason = f"MinIO 不可用（{type(exc).__name__}: {str(exc)[:160]}），回退本地目录（fallback）"
        logger.warning("object_store backend=local fallback=true reason=%s", reason)
        return LocalObjectStore(local_dir, fallback_reason=reason), ObjectStoreInfo(
            backend="local", fallback=True, fallback_reason=reason
        )


@dataclass(frozen=True)
class PersistedParsed:
    doc_id: str
    markdown_key: str
    raw_key: str
    markdown_sha256: str
    raw_sha256: str
    backend: str
    fallback: bool
    fallback_reason: str = ""
    markdown_idempotent: bool = False
    raw_idempotent: bool = False
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "doc_id": self.doc_id,
            "markdown_key": self.markdown_key,
            "raw_key": self.raw_key,
            "markdown_sha256": self.markdown_sha256,
            "raw_sha256": self.raw_sha256,
            "backend": self.backend,
            "fallback": self.fallback,
            "fallback_reason": self.fallback_reason,
            "markdown_idempotent": self.markdown_idempotent,
            "raw_idempotent": self.raw_idempotent,
        }


def persist_parsed_document(store: ObjectStore, doc, raw_bytes: bytes | None = None) -> PersistedParsed:
    """把解析产物落对象存储（幂等）：parsed/{doc_id}.md + raw/{sha256}（可选）。"""
    markdown = doc.markdown if isinstance(doc.markdown, str) else ""
    md_bytes = markdown.encode("utf-8")
    md_key = f"parsed/{doc.doc_id}.md"
    md_obj = store.put(md_key, md_bytes)
    if raw_bytes is not None:
        raw_sha = hashlib.sha256(raw_bytes).hexdigest()
        raw_payload = raw_bytes
        raw_key = f"raw/{doc.doc_id}/{raw_sha}"
    else:
        raw_sha = doc.sha256 or md_obj.sha256
        raw_payload = md_bytes
        raw_key = f"raw/{doc.doc_id}/{raw_sha}.md"
    raw_obj = store.put(raw_key, raw_payload)
    return PersistedParsed(
        doc_id=doc.doc_id,
        markdown_key=md_obj.key,
        raw_key=raw_obj.key,
        markdown_sha256=md_obj.sha256,
        raw_sha256=raw_sha,
        backend=md_obj.backend,
        fallback=md_obj.fallback,
        fallback_reason=md_obj.fallback_reason,
        markdown_idempotent=md_obj.idempotent,
        raw_idempotent=raw_obj.idempotent,
    )
