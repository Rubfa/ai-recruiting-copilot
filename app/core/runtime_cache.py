"""配置三级缓存（L1 进程内 LRU+TTL → L2 Redis/NullCache → L3 SQLite config_items）。

口径（P0-G2 / 配置三级缓存架构）：
- L1 命中直接返回同一冻结对象，不访问 L2/L3（source=l1）；L2/L3 命中逐层回填上层；
- L1/L2 只存白名单配置对象（config kind 白名单）与聚合 bundle；业务真源、会话运行态、
  PII、密钥一律拒绝（ConfigNotCacheableError）；
- 读到的对象只读不可变（FrozenDict / tuple / frozen dataclass / frozen Pydantic），
  需要修改时显式 thaw()/copy，不影响缓存；
- bundle 读取在 L3 单事务内取所有依赖当前版本，保证无半新半旧；
- 未配置 REDIS_URL 时 L2=NullCache 且日志显式 l2=disabled（不静默假装启用）；
  M0 即使配置了 REDIS_URL 也显式回退 NullCache 并记录，M1 再接真实 Redis 客户端；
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
from typing import Any, Callable, Iterable, Mapping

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
)
from app.core.immutable import FrozenDict, deep_freeze, thaw
from app.domain.models import ConfigSnapshot

logger = logging.getLogger(__name__)

L2_DISABLED = "disabled"
L2_ENABLED = "enabled"
CONFIG_L2_TTL_SECONDS = 30 * 24 * 3600  # 30 天 + jitter（M1 Redis 路径）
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


def build_l2_cache(redis_url: str | None = None) -> NullCache:
    """M0 只提供 NullCache；即使配置了 REDIS_URL 也显式回退并记录 l2=disabled。"""
    if redis_url:
        logger.info("l2=%s (M0 未接入 Redis 客户端，显式回退 NullCache)", L2_DISABLED)
    return NullCache()


# --------------------------------------------------------------------------- #
# 只读配置对象 / bundle
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ConfigObject:
    kind: str
    logical_key: str
    version: int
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
    return ConfigObject(
        kind=str(payload["kind"]),
        logical_key=str(payload["logical_key"]),
        version=int(payload["version"]),
        value=value,
        value_json=value_json,
        sha256=str(payload["sha256"]),
        schema_version=int(payload.get("schema_version", 1)),
    )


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


# --------------------------------------------------------------------------- #
# RuntimeConfigCache 运行时配置缓存
# --------------------------------------------------------------------------- #
class RuntimeConfigCache:
    """三级配置缓存的读取与失效入口（M0：L1 真实 + L2 NullCache/可注入 + L3 SQLite）。"""

    def __init__(
        self,
        store: ConfigStore,
        *,
        l1: L1Cache | None = None,
        l2: Any = None,
        l1_ttl: float = 180.0,
        jitter_ratio: float = 0.2,
        rng: random.Random | None = None,
    ) -> None:
        self.store = store
        self.l1 = l1 if l1 is not None else L1Cache()
        if l2 is None:
            l2 = build_l2_cache(None)
        self.l2 = l2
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

        payload = self.l2.get(key)
        if payload is not None:
            obj = _object_from_cache_payload(payload)
            self.l1.set(key, obj, ttl_seconds=self._next_l1_ttl())
            self._log_hit(SOURCE_REDIS, key)
            return obj

        row = self.store.get_current(kind, logical_key)
        if row is None:
            raise ConfigNotFound(f"缺少必需配置 {key}（fail-closed，不取默认值）")
        obj = _object_from_row(row)
        try:
            self.l2.set(key, _object_to_cache_payload(obj), ttl_seconds=CONFIG_L2_TTL_SECONDS)
        except Exception as exc:  # L2 故障降级：不阻塞读取，记录显式降级
            logger.warning("l2=degraded key=%s err=%s", key, type(exc).__name__)
        self.l1.set(key, obj, ttl_seconds=self._next_l1_ttl())
        self._log_hit(SOURCE_SQLITE, key)
        return obj

    # ------------------------------------------------------------------ #
    # 读聚合 bundle（单事务一致快照）
    # ------------------------------------------------------------------ #
    def get_bundle(self, name: str = "scene1") -> FrozenBundle:
        if not isinstance(name, str) or not name:
            raise ConfigNotFound("bundle 名称非法（fail-closed）")
        bundle_key = f"bundle:{name}"

        cached = self.l1.get(bundle_key)
        if cached is not None:
            if not isinstance(cached, FrozenBundle):
                raise ConfigStoreError(f"L1 缓存 bundle 类型非法: {bundle_key}")
            self._log_hit(SOURCE_L1, bundle_key)
            return cached

        payload = self.l2.get(bundle_key)
        if payload is not None:
            bundle = _bundle_from_cache_payload(payload)
            self.l1.set(bundle_key, bundle, ttl_seconds=self._next_l1_ttl())
            self._log_hit(SOURCE_REDIS, bundle_key)
            return bundle

        spec = BUNDLE_SPECS.get(name)
        if spec is None:
            raise ConfigNotFound(f"缺少必需配置 bundle:{name}（fail-closed）")
        rows = self.store.read_current_many(spec)
        missing = [key for key in spec if key not in rows]
        if missing:
            raise ConfigNotFound(
                f"缺少必需配置 {missing[0]}（bundle {bundle_key} fail-closed，不取默认值）"
            )
        objs = {key: _object_from_row(rows[key]) for key in spec}
        bundle = _bundle_from_objects(name, objs)
        try:
            self.l2.set(bundle_key, _bundle_to_cache_payload(bundle), ttl_seconds=CONFIG_L2_TTL_SECONDS)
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


__all__ = [
    "CONFIG_L2_TTL_SECONDS",
    "ConfigObject",
    "FrozenBundle",
    "L1Cache",
    "L2_DISABLED",
    "L2_ENABLED",
    "NullCache",
    "RuntimeConfigCache",
    "SOURCE_L1",
    "SOURCE_REDIS",
    "SOURCE_SQLITE",
    "build_l2_cache",
    "compute_bundle_hash",
    "compute_snapshot_hash",
]
