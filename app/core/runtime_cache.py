"""配置三级缓存（L1 进程内 LRU+TTL → L2 Redis/NullCache → L3 SQLite config_items）。

口径（P0-G2 / 配置三级缓存架构）：
- L1 命中直接返回同一冻结对象，不访问 L2/L3（source=l1）；L2/L3 命中逐层回填上层；
- L1/L2 只存白名单配置对象（config kind 白名单）与聚合 bundle；业务真源、会话运行态、
  PII、密钥一律拒绝（ConfigNotCacheableError）；
- 读到的对象只读不可变（FrozenDict / tuple / frozen dataclass / frozen Pydantic），
  需要修改时显式 thaw()/copy，不影响缓存；
- bundle 读取在 L3 单事务内取所有依赖当前版本，保证无半新半旧；
- 未配置 REDIS_URL 或 Redis 不可用时 L2=NullCache 且日志显式 l2=disabled（不静默假装启用）；
- 配置 REDIS_URL 时 L2 使用同步 redis-py 客户端：JSON 字节 + schema 版本，key 前缀
  recruit:cfg:v1:，连接/读超时 200ms/300ms，连接失败熔断 30s；读/写故障记录
  l2=degraded 并回源 L3，损坏 JSON 视为 miss 并删除 key；
- 写路径只走 config-sync（先写库后失效）；本模块只负责读与失效。
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlsplit

from app.core.config import DEFAULT_CONFIG_DIR, ConfigBundle
from app.core.config_store import (
    BUNDLE_SPECS,
    CONFIG_KIND_WHITELIST,
    ConfigNotCacheableError,
    ConfigNotFound,
    ConfigRow,
    ConfigStore,
    ConfigStoreError,
    compute_bundle_hash,
    compute_snapshot_hash,  # re-export 供测试/调用方复用
    sync_config,
)
from app.core.immutable import FrozenDict, deep_freeze, thaw
from app.domain.models import ConfigSnapshot

logger = logging.getLogger(__name__)

L2_DISABLED = "disabled"
L2_ENABLED = "enabled"
CONFIG_L2_TTL_SECONDS = 30 * 24 * 3600  # L2 基准 TTL：30 天，实际写入时再加 0–20% jitter
L2_PREFIX = "recruit:cfg:v1:"
L2_CACHE_SCHEMA_VERSION = 1
L2_CONNECT_TIMEOUT_SECONDS = 0.2
L2_READ_TIMEOUT_SECONDS = 0.3
L2_CIRCUIT_BREAK_SECONDS = 30.0
SOURCE_L1 = "l1"
SOURCE_REDIS = "redis"
SOURCE_SQLITE = "sqlite"

LOGICAL_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
LOGICAL_KEY_MAX_LEN = 128


# --------------------------------------------------------------------------- #
# L2：NullCache（显式降级）
# --------------------------------------------------------------------------- #
class NullCache:
    """Redis 不可用/未配置时的显式空实现：所有读取未命中、写入/删除 no-op。"""

    backend = "null"
    status = L2_DISABLED
    degraded = True

    def __init__(self) -> None:
        logger.info("l2=%s (NullCache: REDIS_URL 未配置或未启用)", L2_DISABLED)

    def get(self, key: str) -> None:  # noqa: ANN001
        return None

    def set(self, key: str, value, ttl_seconds: int = 0) -> None:  # noqa: ANN001
        return None

    def delete(self, key: str) -> bool:
        return False

    def invalidate_prefix(self, prefix: str) -> None:
        return None


# --------------------------------------------------------------------------- #
# L2：RedisCache（同步 redis-py，仅配置缓存；故障显式降级，不阻塞主线）
# --------------------------------------------------------------------------- #
class RedisCache:
    """配置缓存 L2（Redis）：JSON 字节 + schema 版本，key 带固定前缀。

    读/写失败记录 l2=degraded 后降级（get 返回 None、set 丢弃），由上层回源 L3；
    delete 失败向上抛出，保证 config-sync 报失效失败而不是悄悄留下旧缓存。
    """

    backend = "redis"
    status = L2_ENABLED

    def __init__(
        self,
        client: Any,
        *,
        prefix: str = L2_PREFIX,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self.prefix = prefix
        self._clock = clock
        self._circuit_open_until = 0.0
        self._last_degraded = False

    @property
    def degraded(self) -> bool:
        """运行期是否发生 L2 降级（熔断中或最近一次读写失败），供 /api/health 只读观察。"""
        return self._circuit_open() or self._last_degraded

    def _full_key(self, key: str) -> str:
        return f"{self.prefix}{key}"

    def _circuit_open(self) -> bool:
        return self._clock() < self._circuit_open_until

    def _trip_circuit(self) -> None:
        self._circuit_open_until = self._clock() + L2_CIRCUIT_BREAK_SECONDS

    @staticmethod
    def _encode_envelope(value: Any) -> bytes:
        envelope = {"schema_version": L2_CACHE_SCHEMA_VERSION, "payload": value}
        return json.dumps(
            envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")

    @staticmethod
    def _decode_envelope(raw: Any) -> Any:
        if isinstance(raw, (bytes, bytearray)):
            text = bytes(raw).decode("utf-8")
        elif isinstance(raw, str):
            text = raw
        else:
            raise ValueError("Redis 返回值类型非法")
        envelope = json.loads(text)
        if (
            not isinstance(envelope, dict)
            or envelope.get("schema_version") != L2_CACHE_SCHEMA_VERSION
            or "payload" not in envelope
        ):
            raise ValueError("L2 缓存信封格式或 schema 版本非法")
        return envelope["payload"]

    def ping(self) -> bool:
        try:
            self._client.ping()
            return True
        except Exception:  # noqa: BLE001
            return False

    def get(self, key: str) -> Any | None:
        if self._circuit_open():
            return None
        full_key = self._full_key(key)
        try:
            raw = self._client.get(full_key)
        except Exception as exc:  # noqa: BLE001
            self._last_degraded = True
            self._trip_circuit()
            logger.warning(
                "l2=degraded backend=redis op=get key=%s err=%s circuit_open=%ss",
                key,
                type(exc).__name__,
                int(L2_CIRCUIT_BREAK_SECONDS),
            )
            return None
        self._last_degraded = False
        if raw is None:
            return None
        try:
            return self._decode_envelope(raw)
        except Exception as exc:  # noqa: BLE001
            logger.warning("l2=corrupt backend=redis key=%s err=%s", key, type(exc).__name__)
            try:
                self._client.delete(full_key)
            except Exception:  # noqa: BLE001
                pass
            return None

    def set(self, key: str, value: Any, ttl_seconds: int = 0) -> None:
        if self._circuit_open():
            return None
        full_key = self._full_key(key)
        data = self._encode_envelope(value)
        try:
            if ttl_seconds and ttl_seconds > 0:
                self._client.set(full_key, data, ex=max(1, int(round(ttl_seconds))))
            else:
                self._client.set(full_key, data)
        except Exception as exc:  # noqa: BLE001
            self._last_degraded = True
            # 写失败不影响本次返回与 SQLite 提交，也不熔断读路径；下次回源会重试写入
            logger.error("l2=degraded backend=redis op=set key=%s err=%s", key, type(exc).__name__)
        else:
            self._last_degraded = False
        return None

    def delete(self, key: str) -> bool:
        full_key = self._full_key(key)
        try:
            return bool(self._client.delete(full_key))
        except Exception as exc:  # noqa: BLE001
            logger.error("l2=degraded backend=redis op=delete key=%s err=%s", key, type(exc).__name__)
            raise

    def invalidate_prefix(self, prefix: str) -> int:
        """按前缀 SCAN + 删除（禁止 FLUSHALL，避免影响同 Redis 的其它用途）。"""
        match = f"{self.prefix}{prefix}*"
        try:
            keys = list(self._client.scan_iter(match=match, count=100))
            if not keys:
                return 0
            return int(self._client.delete(*keys))
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "l2=degraded backend=redis op=invalidate_prefix err=%s",
                type(exc).__name__,
            )
            raise

    def close(self) -> None:
        close = getattr(self._client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001
                pass


# --------------------------------------------------------------------------- #
# L1：进程内 LRU + TTL（只存配置资产读模型）
# --------------------------------------------------------------------------- #
class L1Cache:
    """进程内 L1 缓存：OrderedDict LRU + 可选 TTL + 线程锁。"""

    def __init__(
        self,
        max_items: int = 2048,
        *,
        ttl_seconds: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_items = max(1, int(max_items))
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._lock = threading.RLock()
        self._store: OrderedDict[str, tuple[Any, float | None]] = OrderedDict()

    def get(self, key: str) -> Any:
        with self._lock:
            item = self._store.get(key)
            if item is None:
                return None
            value, expires_at = item
            if expires_at is not None and self._clock() >= expires_at:
                self._store.pop(key, None)
                return None
            self._store.move_to_end(key)
            return value

    def set(self, key: str, value: Any, ttl_seconds: float | None = None) -> None:
        with self._lock:
            ttl = self.ttl_seconds if ttl_seconds is None else ttl_seconds
            expires_at = None if not ttl or ttl <= 0 else self._clock() + float(ttl)
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = (value, expires_at)
            while len(self._store) > self.max_items:
                self._store.popitem(last=False)

    def delete(self, key: str) -> bool:
        with self._lock:
            return self._store.pop(key, None) is not None

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)


def _safe_redis_endpoint(redis_url: str) -> str:
    """日志用 Redis 端点（去掉用户名密码，避免凭据进日志）。"""
    try:
        parts = urlsplit(redis_url)
        host = parts.hostname or "localhost"
        port = parts.port or 6379
        db = (parts.path or "/0").lstrip("/") or "0"
        return f"{host}:{port}/{db}"
    except Exception:  # noqa: BLE001
        return "redis"


def build_l2_cache(redis_url: str | None = None) -> NullCache | RedisCache:
    """按 REDIS_URL 构建 L2：可用返回 RedisCache，未配置/不可用显式回退 NullCache。"""
    if not redis_url:
        return NullCache()
    endpoint = _safe_redis_endpoint(redis_url)
    try:
        import redis  # type: ignore[import-not-found]
        client = redis.Redis.from_url(
            redis_url,
            decode_responses=False,
            socket_connect_timeout=L2_CONNECT_TIMEOUT_SECONDS,
            socket_timeout=L2_READ_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "l2=%s (Redis 初始化失败 %s，显式回退 NullCache: %s)",
            L2_DISABLED,
            endpoint,
            type(exc).__name__,
        )
        return NullCache()
    try:
        client.ping()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "l2=%s (Redis 连接失败 %s，显式回退 NullCache: %s)",
            L2_DISABLED,
            endpoint,
            type(exc).__name__,
        )
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass
        return NullCache()
    logger.info("l2=%s backend=redis endpoint=%s prefix=%s", L2_ENABLED, endpoint, L2_PREFIX)
    return RedisCache(client)


# --------------------------------------------------------------------------- #
# 只读配置对象 / bundle
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ConfigObject:
    kind: str
    logical_key: str
    version: int | str  # 配置项为 int 版本；面试 Prompt 伪对象使用模板版本字符串（如 "v0.1"）
    value: Any  # FrozenDict 不可变字典
    value_json: str
    sha256: str
    schema_version: int = 1

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.logical_key}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "kind": self.kind,
            "logical_key": self.logical_key,
            "version": self.version,
            "value": thaw(self.value),
            "sha256": self.sha256,
            "schema_version": self.schema_version,
        }


@dataclass(frozen=True)
class FrozenBundle:
    name: str
    bundle_key: str
    snapshot: ConfigSnapshot
    items: Mapping[str, ConfigObject]
    versions: Mapping[str, str]
    bundle_hash: str

    def get(self, key: str) -> ConfigObject | None:
        return self.items.get(key)

    @property
    def settings(self) -> ConfigObject:
        return self.items["settings:global"]

    @property
    def rubric(self) -> ConfigObject:
        return self.items["rubric:match_11d"]

    @property
    def taxonomy(self) -> ConfigObject:
        """简历章节 taxonomy（配置第 5 项 rubric:resume_taxonomy）。"""
        return self.items["rubric:resume_taxonomy"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "bundle_key": self.bundle_key,
            "bundle_hash": self.bundle_hash,
            "snapshot": self.snapshot.model_dump(),
            "versions": dict(self.versions),
            "items": {k: v.to_dict() for k, v in self.items.items()},
        }


def _object_from_row(row: ConfigRow) -> ConfigObject:
    value = deep_freeze(row.value)
    return ConfigObject(
        kind=row.kind,
        logical_key=row.logical_key,
        version=int(row.version),
        value=value,
        value_json=row.value_json,
        sha256=row.sha256,
        schema_version=int(row.schema_version),
    )


def _object_to_cache_payload(obj: ConfigObject) -> dict[str, Any]:
    return {
        "type": "config_object",
        "kind": obj.kind,
        "logical_key": obj.logical_key,
        "version": obj.version,
        "value_json": obj.value_json,
        "sha256": obj.sha256,
        "schema_version": obj.schema_version,
    }


def _object_from_cache_payload(payload: Any) -> ConfigObject:
    if isinstance(payload, ConfigObject):
        return payload
    if not isinstance(payload, dict):
        raise ConfigStoreError("L2 缓存配置对象格式非法")
    value_json = str(payload["value_json"])
    value = deep_freeze(json.loads(value_json))
    raw_version = payload["version"]
    try:
        version: int | str = int(raw_version)
    except (TypeError, ValueError):
        version = str(raw_version)
    return ConfigObject(
        kind=str(payload["kind"]),
        logical_key=str(payload["logical_key"]),
        version=version,
        value=value,
        value_json=value_json,
        sha256=str(payload["sha256"]),
        schema_version=int(payload.get("schema_version", 1)),
    )


def prompt_bundle_objects(loader: Any = None) -> dict[str, ConfigObject]:
    """构建场景二 5 个面试 Prompt 的只读伪配置对象（不写入 config_items）。

    key 形如 prompt:<模板名>；sha256 取模板真实文件哈希（PromptLoader），
    version 取模板 front-matter 版本字符串；纳入 persona bundle 与 bundle_hash。
    """
    from app.core.personas import INTERVIEW_PROMPT_NAMES
    from app.core.prompts import PromptLoader

    prompt_loader = loader if loader is not None else PromptLoader()
    out: dict[str, ConfigObject] = {}
    for name in INTERVIEW_PROMPT_NAMES:
        tpl = prompt_loader.load(name)
        value = {
            "name": name,
            "version": tpl.version,
            "prompt_version": tpl.prompt_version,
            "model": tpl.model,
            "changelog": list(tpl.changelog),
            "sha256": tpl.sha256,
        }
        value_json = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        out[f"prompt:{name}"] = ConfigObject(
            kind="prompt",
            logical_key=name,
            version=tpl.version,
            value=deep_freeze(value),
            value_json=value_json,
            sha256=tpl.sha256,
            schema_version=1,
        )
    return out


def _bundle_from_objects(name: str, objs: Mapping[str, ConfigObject]) -> FrozenBundle:
    items = {k: objs[k] for k in sorted(objs)}
    versions = {k: str(v.version) for k, v in items.items()}
    items_hash = {k: v.sha256 for k, v in items.items()}
    bundle_hash = compute_bundle_hash(items_hash)
    snapshot = ConfigSnapshot(versions=versions, bundle_hash=bundle_hash, items_hash=items_hash)
    return FrozenBundle(
        name=name,
        bundle_key=f"bundle:{name}",
        snapshot=snapshot,
        items=FrozenDict(items),
        versions=FrozenDict(versions),
        bundle_hash=bundle_hash,
    )


def _bundle_to_cache_payload(bundle: FrozenBundle) -> dict[str, Any]:
    return {
        "type": "config_bundle",
        "name": bundle.name,
        "bundle_hash": bundle.bundle_hash,
        "items": [_object_to_cache_payload(obj) for obj in bundle.items.values()],
    }


def _bundle_from_cache_payload(payload: Any) -> FrozenBundle:
    if isinstance(payload, FrozenBundle):
        return payload
    if not isinstance(payload, dict) or payload.get("type") != "config_bundle":
        raise ConfigStoreError("L2 缓存 bundle 格式非法")
    raw_items = payload.get("items") or []
    objs = {}
    for raw in raw_items:
        obj = _object_from_cache_payload(raw)
        objs[obj.key] = obj
    return _bundle_from_objects(str(payload["name"]), objs)


def resolve_bundle_spec(name: str) -> tuple[str, ...] | None:
    """bundle 名称 → 依赖配置项列表；支持 scene1 与场景二 persona:<persona_id>。"""
    spec = BUNDLE_SPECS.get(name)
    if spec is not None:
        return spec
    if name.startswith("persona:"):
        persona_id = name.split(":", 1)[1]
        from app.core.personas import PERSONA_IDS

        if persona_id in PERSONA_IDS:
            from app.core.config_store import persona_bundle_spec

            return persona_bundle_spec(persona_id)
    return None


# --------------------------------------------------------------------------- #
# RuntimeConfigCache 运行时配置缓存
# --------------------------------------------------------------------------- #
class RuntimeConfigCache:
    """三级配置缓存的读取与失效入口（L1 真实 + L2 Redis/NullCache/可注入 + L3 SQLite）。"""

    def __init__(
        self,
        store: ConfigStore,
        *,
        l1: L1Cache | None = None,
        l2: Any = None,
        l1_ttl: float = 180.0,
        jitter_ratio: float = 0.2,
        rng: random.Random | None = None,
        prompt_loader: Any = None,
    ) -> None:
        self.store = store
        self.l1 = l1 if l1 is not None else L1Cache()
        if l2 is None:
            l2 = build_l2_cache(None)
        self.l2 = l2
        self.prompt_loader = prompt_loader
        self.l1_ttl = float(l1_ttl)
        self.jitter_ratio = float(jitter_ratio)
        self._rng = rng if rng is not None else random.Random()
        self.last_source: str = ""
        self.last_key: str = ""

    # ------------------------------------------------------------------ #
    # key 校验
    # ------------------------------------------------------------------ #
    @staticmethod
    def validate_kind(kind: Any) -> str:
        if not isinstance(kind, str) or kind not in CONFIG_KIND_WHITELIST:
            raise ConfigNotCacheableError(
                f"对象 {kind!r} 不在配置缓存白名单，禁止缓存业务真源/运行态/PII/密钥"
            )
        return kind

    @staticmethod
    def validate_logical_key(logical_key: Any) -> str:
        if (
            not isinstance(logical_key, str)
            or not logical_key
            or len(logical_key) > LOGICAL_KEY_MAX_LEN
            or ".." in logical_key
            or not LOGICAL_KEY_RE.fullmatch(logical_key)
        ):
            raise ConfigNotCacheableError(f"非法配置 logical_key: {logical_key!r}")
        return logical_key

    def _next_l1_ttl(self) -> float:
        if self.l1_ttl <= 0:
            return 0.0
        return self.l1_ttl * (1.0 + self._rng.uniform(0.0, self.jitter_ratio))

    def _next_l2_ttl(self) -> float:
        """L2 TTL 同样加 0–20% jitter，避免多 worker 同时过期打回 SQLite。"""
        return CONFIG_L2_TTL_SECONDS * (1.0 + self._rng.uniform(0.0, self.jitter_ratio))

    def _l2_get(self, key: str) -> Any | None:
        """L2 读故障降级为 miss（由上层继续回源 L3），不让 Redis 故障打断读取。"""
        try:
            return self.l2.get(key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("l2=degraded key=%s err=%s", key, type(exc).__name__)
            return None

    def _l2_delete_quiet(self, key: str) -> None:
        """删除损坏的 L2 条目；删除失败只告警，不影响后续回源重建。"""
        try:
            self.l2.delete(key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("l2=degraded key=%s err=%s", key, type(exc).__name__)

    def _log_hit(self, source: str, key: str) -> None:
        self.last_source = source
        self.last_key = key
        logger.info("config cache source=%s key=%s", source, key)

    # ------------------------------------------------------------------ #
    # 读单个配置对象
    # ------------------------------------------------------------------ #
    def get_object(self, kind: str, logical_key: str) -> ConfigObject:
        self.validate_kind(kind)
        self.validate_logical_key(logical_key)
        key = f"{kind}:{logical_key}"

        cached = self.l1.get(key)
        if cached is not None:
            if not isinstance(cached, ConfigObject):
                raise ConfigStoreError(f"L1 缓存对象类型非法: {key}")
            self._log_hit(SOURCE_L1, key)
            return cached

        payload = self._l2_get(key)
        if payload is not None:
            try:
                obj = _object_from_cache_payload(payload)
            except Exception as exc:  # noqa: BLE001
                # L2 内容损坏/结构不兼容：视为 miss，删除坏 key 后回源 L3 重建
                logger.warning("l2=corrupt key=%s err=%s", key, type(exc).__name__)
                self._l2_delete_quiet(key)
            else:
                self.l1.set(key, obj, ttl_seconds=self._next_l1_ttl())
                self._log_hit(SOURCE_REDIS, key)
                return obj

        row = self.store.get_current(kind, logical_key)
        if row is None:
            raise ConfigNotFound(f"缺少必需配置 {key}（fail-closed，不取默认值）")
        obj = _object_from_row(row)
        try:
            self.l2.set(key, _object_to_cache_payload(obj), ttl_seconds=self._next_l2_ttl())
        except Exception as exc:  # L2 故障降级：不阻塞读取，记录显式降级
            logger.warning("l2=degraded key=%s err=%s", key, type(exc).__name__)
        self.l1.set(key, obj, ttl_seconds=self._next_l1_ttl())
        self._log_hit(SOURCE_SQLITE, key)
        return obj

    # ------------------------------------------------------------------ #
    # 读聚合 bundle（单事务一致快照）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _persona_prompts_stale(bundle: FrozenBundle, prompts: Mapping[str, ConfigObject]) -> bool:
        """persona bundle 的 Prompt 子项是否与当前模板文件不一致（不一致视为缓存过期）。"""
        for key, current in prompts.items():
            item = bundle.items.get(key)
            if item is None or item.sha256 != current.sha256 or str(item.version) != str(current.version):
                return True
        return False

    def get_bundle(self, name: str = "scene1") -> FrozenBundle:
        if not isinstance(name, str) or not name:
            raise ConfigNotFound("bundle 名称非法（fail-closed）")
        bundle_key = f"bundle:{name}"
        is_persona = name.startswith("persona:")
        spec = resolve_bundle_spec(name)
        if spec is None:
            raise ConfigNotFound(f"缺少必需配置 bundle:{name}（fail-closed）")

        def _missing_items(bundle: FrozenBundle) -> list[str]:
            """旧版本 bundle（如配置 4→5 升级前的 4 项 L2 缓存）缺项检测。"""
            return [key for key in spec if key not in bundle.items]

        # 仅 persona bundle 需要校验 5 个面试 Prompt；先算当前 Prompt 指纹，缓存命中时比对
        current_prompts = prompt_bundle_objects(self.prompt_loader) if is_persona else {}

        cached = self.l1.get(bundle_key)
        if cached is not None:
            if not isinstance(cached, FrozenBundle):
                raise ConfigStoreError(f"L1 缓存 bundle 类型非法: {bundle_key}")
            if cached.name != name:
                raise ConfigStoreError(
                    f"L1 缓存 bundle 名称不匹配: {bundle_key} 实际 name={cached.name!r}"
                )
            l1_missing = _missing_items(cached)
            if l1_missing:
                # S1-b P2-1：旧 4 项 bundle 视为过期，删 L1 后回源 L2/L3 重建
                logger.warning(
                    "l1=stale key=%s missing=%s", bundle_key, ",".join(l1_missing)
                )
                self.l1.delete(bundle_key)
                cached = None
            if cached is not None and (
                not is_persona or not self._persona_prompts_stale(cached, current_prompts)
            ):
                self._log_hit(SOURCE_L1, bundle_key)
                return cached
            if cached is not None:
                # Prompt 模板已变化：L1 旧 bundle 失效，回源重建
                self.l1.delete(bundle_key)

        payload = self._l2_get(bundle_key)
        if payload is not None:
            try:
                bundle = _bundle_from_cache_payload(payload)
                if bundle.name != name:
                    raise ConfigStoreError(
                        f"L2 bundle 名称不匹配: {bundle_key} 实际 name={bundle.name!r}"
                    )
                l2_missing = _missing_items(bundle)
                if l2_missing:
                    raise ConfigStoreError(
                        f"L2 bundle 过期，缺少必需配置项: {','.join(l2_missing)}"
                    )
            except Exception as exc:  # noqa: BLE001
                # L2 内容损坏/旧 schema 缺项/结构不兼容：视为 miss，删除坏 key 后回源 L3 重建
                logger.warning("l2=corrupt key=%s err=%s", bundle_key, type(exc).__name__)
                self._l2_delete_quiet(bundle_key)
            else:
                if not is_persona or not self._persona_prompts_stale(bundle, current_prompts):
                    self.l1.set(bundle_key, bundle, ttl_seconds=self._next_l1_ttl())
                    self._log_hit(SOURCE_REDIS, bundle_key)
                    return bundle
                # Prompt 模板已变化：L2 旧 bundle 失效，回源 SQLite 重建
                self._l2_delete_quiet(bundle_key)

        rows = self.store.read_current_many(spec)
        missing = [key for key in spec if key not in rows]
        if missing:
            raise ConfigNotFound(
                f"缺少必需配置 {missing[0]}（bundle {bundle_key} fail-closed，不取默认值）"
            )
        objs = {key: _object_from_row(rows[key]) for key in spec}
        if is_persona:
            # persona bundle 额外纳入 5 个面试 Prompt（版本+真实 sha256），不进入 config_items
            objs.update(current_prompts)
        bundle = _bundle_from_objects(name, objs)
        try:
            self.l2.set(bundle_key, _bundle_to_cache_payload(bundle), ttl_seconds=self._next_l2_ttl())
        except Exception as exc:
            logger.warning("l2=degraded key=%s err=%s", bundle_key, type(exc).__name__)
        self.l1.set(bundle_key, bundle, ttl_seconds=self._next_l1_ttl())
        self._log_hit(SOURCE_SQLITE, bundle_key)
        return bundle

    # ------------------------------------------------------------------ #
    # 失效（config-sync 写库提交后调用）
    # ------------------------------------------------------------------ #
    def invalidate(self, keys: Iterable[str]) -> list[str]:
        """失效给定 key：先 L1 后 L2；任一 key 失败不中断其余 key，最后汇总抛错。"""
        deleted: list[str] = []
        errors: list[str] = []
        for key in dict.fromkeys(keys):
            try:
                removed_l1 = bool(self.l1.delete(key))
                removed_l2 = bool(self.l2.delete(key))
                if removed_l1 or removed_l2:
                    deleted.append(key)
            except Exception as exc:  # 聚合错误后上抛，由 config-sync 报非零退出
                errors.append(f"{key}: {type(exc).__name__}: {exc}")
        if errors:
            raise ConfigStoreError("缓存失效失败: " + "; ".join(errors))
        return deleted

    def record_snapshot(self, scope: str, ref_id: str, snapshot: ConfigSnapshot) -> str:
        return self.store.record_snapshot(
            scope,
            ref_id,
            versions=dict(snapshot.versions),
            bundle_hash=snapshot.bundle_hash,
        )


# --------------------------------------------------------------------------- #
# 运行时接线：L3/L2/L1 冻结 bundle → 引擎 ConfigBundle
# --------------------------------------------------------------------------- #
_SCENE1_REQUIRED_ITEMS = (
    "settings:global",
    "rubric:match_11d",
    "questions:default",
    "interview:default",
    "rubric:resume_taxonomy",
)


def frozen_bundle_to_config_bundle(
    bundle: FrozenBundle,
    *,
    root: str | Path | None = None,
) -> ConfigBundle:
    """把 config_items 冻结 bundle 转为引擎现有 ``ConfigBundle``（不读取 YAML 文件）。"""
    if not isinstance(bundle, FrozenBundle) or bundle.name != "scene1":
        raise ConfigStoreError(f"仅支持 scene1 冻结 bundle，收到: {getattr(bundle, 'name', None)!r}")
    items = bundle.items
    missing = [key for key in _SCENE1_REQUIRED_ITEMS if key not in items]
    if missing:
        raise ConfigNotFound(f"bundle scene1 缺少必需配置项: {', '.join(missing)}（fail-closed）")
    base_root = Path(root) if root is not None else DEFAULT_CONFIG_DIR
    raw_sha256 = {
        "settings.yaml": str(items["settings:global"].sha256),
        "rubrics/match_11d.yaml": str(items["rubric:match_11d"].sha256),
        "questions.yaml": str(items["questions:default"].sha256),
        "interview.yaml": str(items["interview:default"].sha256),
        "rubrics/resume_taxonomy.yaml": str(items["rubric:resume_taxonomy"].sha256),
    }
    return ConfigBundle(
        root=base_root,
        settings=items["settings:global"].value,
        rubric=items["rubric:match_11d"].value,
        questions=items["questions:default"].value,
        interview=items["interview:default"].value,
        raw_sha256=raw_sha256,
        snapshot=bundle.snapshot,
        taxonomy=items["rubric:resume_taxonomy"].value,
    )


def build_runtime_config_cache(
    settings: Any,
    *,
    business_db_path: str | Path | None = None,
    prompt_loader: Any = None,
) -> RuntimeConfigCache:
    """按 Settings 构造 L1 + L2（REDIS_URL 配置时真实 Redis，否则显式 NullCache）+ L3。"""
    db_path = business_db_path if business_db_path is not None else getattr(settings, "business_db_path", None)
    if db_path is None:
        raise ConfigStoreError("缺少业务库路径，无法构造运行时配置缓存")
    redis_url = getattr(settings, "redis_url", None)
    return RuntimeConfigCache(
        ConfigStore(db_path),
        l1=L1Cache(),
        l2=build_l2_cache(redis_url),
        prompt_loader=prompt_loader,
    )


def resolve_runtime_bundle(
    settings: Any,
    *,
    name: str = "scene1",
    business_db_path: str | Path | None = None,
    config_dir: str | Path | None = None,
    prompt_loader: Any = None,
    cache: RuntimeConfigCache | None = None,
) -> tuple[ConfigBundle, RuntimeConfigCache]:
    """解析运行时配置 bundle（严格 L1 → L2 → L3，仅冷启动/全链路 miss 才触达 L3）。

    口径：
    - 读取路径统一委托 ``RuntimeConfigCache.get_bundle``：L1 命中直接返回；
      L1 miss → L2（Redis）命中后回填 L1 并设 TTL；L2 miss → L3 单事务读取后
      回填 L1/L2 并设 TTL；热路径绝不额外直查 L3 SQLite（防止高并发击穿数据库）；
    - 仅当 L1/L2/L3 全链路 miss（ConfigNotFound，冷启动/缓存失效）时才查 L3：
      * 5 项配置全缺（新库/首次启动）→ 调用 ``sync_config`` 从 YAML 校验后写入 L3；
      * 部分缺项 → fail-closed（ConfigNotFound），不自动补写；需显式 ``config-sync``；
      * 5 项齐全但缓存构造失败 → 原样重抛；不读取 YAML、不自动覆盖已有配置；
    - 配置变更必须经 ``config-sync`` 写库并失效缓存，未写库的 YAML 修改不生效。
    """
    if name != "scene1":
        raise ConfigNotFound(f"仅支持 scene1 运行时配置 bundle，收到: {name!r}")
    db_path = business_db_path if business_db_path is not None else getattr(settings, "business_db_path", None)
    if db_path is None:
        raise ConfigStoreError("缺少业务库路径，无法解析运行时配置")
    cfg_dir_raw = config_dir if config_dir is not None else getattr(settings, "config_dir", None)
    cfg_root = Path(cfg_dir_raw) if cfg_dir_raw else DEFAULT_CONFIG_DIR
    runtime_cache = (
        cache
        if cache is not None
        else build_runtime_config_cache(settings, business_db_path=db_path, prompt_loader=prompt_loader)
    )
    spec = BUNDLE_SPECS[name]
    try:
        # 热路径：L1 → L2 → L3（由缓存内部完成读取与回填 TTL），此处不额外触碰 L3。
        frozen = runtime_cache.get_bundle(name)
    except ConfigNotFound:
        # 冷路径：仅当 L1 miss、L2 miss、L3 也缺项（含新库）时才检查 L3 做首启或 fail-closed。
        present = runtime_cache.store.read_current_many(spec)
        if not present:
            sync_config(
                root=cfg_root,
                store=runtime_cache.store,
                cache=runtime_cache,
                include_interview_assets=False,
            )
            logger.info("config bootstrap: seeded config_items from %s", cfg_root)
            frozen = runtime_cache.get_bundle(name)
        elif len(present) < len(spec):
            missing = sorted(key for key in spec if key not in present)
            raise ConfigNotFound(
                f"缺少必需配置 {missing[0]}（bundle:scene1 fail-closed；"
                f"已有 {len(present)}/{len(spec)} 项，请先执行 config-sync 补齐）"
            ) from None
        else:
            # 5 项齐全但 bundle 仍无法从缓存构造（例如并发失效/损坏）：fail-closed 重抛。
            raise
    return frozen_bundle_to_config_bundle(frozen, root=cfg_root), runtime_cache


__all__ = [
    "CONFIG_L2_TTL_SECONDS",
    "ConfigObject",
    "FrozenBundle",
    "L1Cache",
    "L2_CACHE_SCHEMA_VERSION",
    "L2_CIRCUIT_BREAK_SECONDS",
    "L2_DISABLED",
    "L2_ENABLED",
    "L2_PREFIX",
    "NullCache",
    "RedisCache",
    "RuntimeConfigCache",
    "resolve_bundle_spec",
    "SOURCE_L1",
    "SOURCE_REDIS",
    "SOURCE_SQLITE",
    "build_l2_cache",
    "build_runtime_config_cache",
    "compute_bundle_hash",
    "compute_snapshot_hash",
    "frozen_bundle_to_config_bundle",
    "prompt_bundle_objects",
    "resolve_runtime_bundle",
]
