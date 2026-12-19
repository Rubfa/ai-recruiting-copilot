"""L2 Redis 配置缓存接入测试：前缀/信封/TTL 抖动/熔断/损坏回源/失效失败收敛。"""
from __future__ import annotations

import fnmatch
import json
import logging
import shutil
from pathlib import Path
from typing import Any

import pytest

from app.core.config_store import (
    ConfigInvalidationError,
    ConfigStore,
    sync_config,
)
from app.core.runtime_cache import (
    CONFIG_L2_TTL_SECONDS,
    L1Cache,
    L2_CIRCUIT_BREAK_SECONDS,
    L2_CACHE_SCHEMA_VERSION,
    L2_PREFIX,
    NullCache,
    RedisCache,
    RuntimeConfigCache,
    SOURCE_L1,
    SOURCE_REDIS,
    SOURCE_SQLITE,
    build_l2_cache,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_SRC = REPO_ROOT / "config"

# M1 契约验收门禁：本文件 9 条用例随 `pytest -m m1_contract` 一起执行
pytestmark = pytest.mark.m1_contract


class _FakeRedisClient:
    """最小同步 Redis 替身：只实现本模块用到的命令，并可注入故障。"""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self.expiry: dict[str, int] = {}
        self.fail_get = False
        self.fail_set = False
        self.fail_delete = False
        self.ping_ok = True
        self.get_calls = 0
        self.set_calls = 0

    def ping(self) -> bool:
        if not self.ping_ok:
            raise ConnectionError("redis ping 失败")
        return True

    def get(self, key: str) -> bytes | None:
        self.get_calls += 1
        if self.fail_get:
            raise ConnectionError("redis get 失败")
        return self.data.get(key)

    def set(self, key: str, value: bytes, ex: int | None = None) -> bool:
        self.set_calls += 1
        if self.fail_set:
            raise ConnectionError("redis set 失败")
        self.data[key] = value
        if ex is None:
            self.expiry.pop(key, None)
        else:
            self.expiry[key] = int(ex)
        return True

    def delete(self, *keys: str) -> int:
        if self.fail_delete:
            raise ConnectionError("redis delete 失败")
        removed = 0
        for key in keys:
            if key in self.data:
                del self.data[key]
                self.expiry.pop(key, None)
                removed += 1
        return removed

    def scan_iter(self, match: str = "*", count: int = 100):
        # 按前缀/通配符遍历，模拟 SCAN 而非 KEYS/FLUSHALL
        for key in list(self.data):
            if fnmatch.fnmatch(key, match):
                yield key

    def close(self) -> None:
        return None


class _FixedRng:
    """固定 jitter 的随机源，便于断言 TTL 精确值。"""

    def __init__(self, value: float) -> None:
        self.value = value

    def uniform(self, a: float, b: float) -> float:
        assert a == 0.0 and b == 0.2
        return self.value


def _copy_config(tmp_path: Path) -> Path:
    dst = tmp_path / "config"
    shutil.copytree(CONFIG_SRC, dst)
    return dst


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="")


@pytest.mark.unit
def test_redis_cache_envelope_prefix_and_ttl_roundtrip():
    fake = _FakeRedisClient()
    cache = RedisCache(fake)
    payload = {"type": "config_object", "kind": "rubric", "logical_key": "match_11d"}

    cache.set("rubric:match_11d", payload, ttl_seconds=123)

    full_key = f"{L2_PREFIX}rubric:match_11d"
    assert full_key in fake.data
    envelope = json.loads(fake.data[full_key].decode("utf-8"))
    assert envelope["schema_version"] == L2_CACHE_SCHEMA_VERSION
    assert envelope["payload"] == payload
    assert fake.expiry[full_key] == 123
    assert cache.get("rubric:match_11d") == payload
    assert cache.backend == "redis" and cache.status == "enabled"


@pytest.mark.unit
def test_redis_cache_corrupt_and_wrong_schema_are_miss_and_deleted(caplog):
    fake = _FakeRedisClient()
    cache = RedisCache(fake)
    full_key = f"{L2_PREFIX}rubric:match_11d"

    fake.data[full_key] = b"{not valid json"
    with caplog.at_level(logging.WARNING, logger="app.core.runtime_cache"):
        assert cache.get("rubric:match_11d") is None
    assert full_key not in fake.data
    assert any("l2=corrupt" in record.getMessage() for record in caplog.records)

    # schema 版本不匹配也按损坏处理：删除并回源
    fake.data[full_key] = json.dumps({"schema_version": 999, "payload": {"a": 1}}).encode("utf-8")
    assert cache.get("rubric:match_11d") is None
    assert full_key not in fake.data


@pytest.mark.unit
def test_redis_cache_read_failure_opens_circuit_30s_then_recovers(caplog):
    now = [100.0]
    fake = _FakeRedisClient()
    fake.fail_get = True
    cache = RedisCache(fake, clock=lambda: now[0])

    with caplog.at_level(logging.WARNING, logger="app.core.runtime_cache"):
        assert cache.get("settings:global") is None
    assert fake.get_calls == 1
    assert any("l2=degraded" in record.getMessage() for record in caplog.records)

    # 熔断 30 秒内不再访问 Redis，避免每次读都等超时
    now[0] += L2_CIRCUIT_BREAK_SECONDS - 1
    assert cache.get("settings:global") is None
    assert fake.get_calls == 1

    # 熔断到期后半开重试：本次仍失败则重新熔断
    now[0] += 2
    assert cache.get("settings:global") is None
    assert fake.get_calls == 2

    # 再过一个周期后 Redis 恢复，读取成功
    now[0] += L2_CIRCUIT_BREAK_SECONDS + 1
    fake.fail_get = False
    raw = json.dumps({"schema_version": L2_CACHE_SCHEMA_VERSION, "payload": {"ok": True}}).encode("utf-8")
    fake.data[f"{L2_PREFIX}settings:global"] = raw
    assert cache.get("settings:global") == {"ok": True}
    assert fake.get_calls == 3


@pytest.mark.unit
def test_redis_cache_write_failure_degrades_without_circuit_or_raise(caplog):
    fake = _FakeRedisClient()
    fake.fail_set = True
    cache = RedisCache(fake)

    with caplog.at_level(logging.ERROR, logger="app.core.runtime_cache"):
        cache.set("rubric:match_11d", {"a": 1}, ttl_seconds=30)
    assert any("op=set" in record.getMessage() for record in caplog.records)

    # 写失败不熔断读路径，下一次 get 仍然尝试访问 Redis
    cache.get("rubric:match_11d")
    assert fake.get_calls == 1


@pytest.mark.unit
def test_redis_cache_delete_failure_raises_and_prefix_scan_only():
    fake = _FakeRedisClient()
    cache = RedisCache(fake)
    fake.data[f"{L2_PREFIX}rubric:a"] = b"x"
    fake.data[f"{L2_PREFIX}bundle:scene1"] = b"y"
    fake.data["other:service:key"] = b"z"

    assert cache.invalidate_prefix("rubric:") == 1
    assert f"{L2_PREFIX}rubric:a" not in fake.data
    assert f"{L2_PREFIX}bundle:scene1" in fake.data
    assert "other:service:key" in fake.data

    fake.fail_delete = True
    with pytest.raises(ConnectionError):
        cache.delete("bundle:scene1")


@pytest.mark.unit
def test_build_l2_cache_with_redis_redacts_credentials_and_falls_back(monkeypatch, caplog):
    import redis

    fake = _FakeRedisClient()
    calls: dict[str, Any] = {}

    def fake_from_url(url: str, **kwargs: Any):
        calls["url"] = url
        calls["kwargs"] = kwargs
        return fake

    monkeypatch.setattr(redis.Redis, "from_url", fake_from_url)
    with caplog.at_level(logging.INFO, logger="app.core.runtime_cache"):
        l2 = build_l2_cache("redis://:supersecret@localhost:6379/0")
    assert isinstance(l2, RedisCache)
    assert l2.status == "enabled"
    assert calls["kwargs"]["decode_responses"] is False
    assert calls["kwargs"]["socket_connect_timeout"] == 0.2
    assert calls["kwargs"]["socket_timeout"] == 0.3
    logs = "\n".join(record.getMessage() for record in caplog.records)
    assert "l2=enabled" in logs and "localhost:6379/0" in logs
    assert "supersecret" not in logs

    # ping 失败：显式回退 NullCache，日志 l2=disabled
    caplog.clear()
    fake.ping_ok = False
    with caplog.at_level(logging.INFO, logger="app.core.runtime_cache"):
        fallback = build_l2_cache("redis://localhost:6379/0")
    assert isinstance(fallback, NullCache)
    assert any("l2=disabled" in record.getMessage() for record in caplog.records)

    # 初始化异常同样显式降级
    def broken_from_url(url: str, **kwargs: Any):
        raise ValueError("bad url")

    monkeypatch.setattr(redis.Redis, "from_url", broken_from_url)
    assert isinstance(build_l2_cache("redis://bad"), NullCache)


@pytest.mark.integration
def test_runtime_cache_redis_backfill_hit_and_corrupt_rebuild(tmp_path):
    cfg = _copy_config(tmp_path)
    db = tmp_path / "recruit.sqlite"
    store = ConfigStore(db)
    fake = _FakeRedisClient()
    l2 = RedisCache(fake)

    cache1 = RuntimeConfigCache(
        store, l1=L1Cache(), l2=l2, l1_ttl=180.0, rng=_FixedRng(0.0)
    )
    sync_config(root=cfg, store=store, cache=cache1)
    bundle1 = cache1.get_bundle()
    assert cache1.last_source == SOURCE_SQLITE
    bundle_key = f"{L2_PREFIX}bundle:scene1"
    assert bundle_key in fake.data
    # TTL = 30 天 × (1 + 0) = 2592000，且至少 1 秒
    assert fake.expiry[bundle_key] == CONFIG_L2_TTL_SECONDS == 2592000

    # 新进程/新 L1 实例：直接从 Redis 命中并回填 L1
    cache2 = RuntimeConfigCache(
        store, l1=L1Cache(), l2=l2, l1_ttl=180.0, rng=_FixedRng(0.2)
    )
    bundle2 = cache2.get_bundle()
    assert cache2.last_source == SOURCE_REDIS
    assert bundle2.bundle_hash == bundle1.bundle_hash
    assert bundle2.versions == bundle1.versions
    assert cache2.l1.get("bundle:scene1") is bundle2
    # L1 命中不再访问 Redis
    get_calls_before = fake.get_calls
    assert cache2.get_bundle() is bundle2
    assert cache2.last_source == SOURCE_L1
    assert fake.get_calls == get_calls_before

    # L2 中 bundle 损坏：删除坏 key，回源 L3 重建并回填 L2
    fake.data[bundle_key] = b"{broken"
    cache3 = RuntimeConfigCache(
        store, l1=L1Cache(), l2=l2, l1_ttl=180.0, rng=_FixedRng(0.2)
    )
    bundle3 = cache3.get_bundle()
    assert cache3.last_source == SOURCE_SQLITE
    assert bundle3.bundle_hash == bundle1.bundle_hash
    assert bundle_key in fake.data
    assert fake.expiry[bundle_key] == int(CONFIG_L2_TTL_SECONDS * 1.2)
    envelope = json.loads(fake.data[bundle_key].decode("utf-8"))
    assert envelope["payload"]["bundle_hash"] == bundle1.bundle_hash


@pytest.mark.integration
def test_runtime_cache_redis_read_failure_degrades_to_sqlite_and_l1_still_fast(tmp_path, caplog):
    cfg = _copy_config(tmp_path)
    db = tmp_path / "recruit.sqlite"
    store = ConfigStore(db)
    fake = _FakeRedisClient()
    cache = RuntimeConfigCache(store, l1=L1Cache(), l2=RedisCache(fake))
    sync_config(root=cfg, store=store, cache=None)
    fake.fail_get = True

    with caplog.at_level(logging.WARNING, logger="app.core.runtime_cache"):
        bundle = cache.get_bundle()
    assert cache.last_source == SOURCE_SQLITE
    assert bundle.name == "scene1"
    assert any("l2=degraded" in record.getMessage() for record in caplog.records)

    # L1 已回填，后续读取命中 L1，不再尝试 Redis
    calls_before = fake.get_calls
    assert cache.get_bundle() is bundle
    assert cache.last_source == SOURCE_L1
    assert fake.get_calls == calls_before


@pytest.mark.integration
def test_config_sync_redis_invalidation_failure_after_commit_then_retry(tmp_path):
    cfg = _copy_config(tmp_path)
    db = tmp_path / "recruit.sqlite"
    store = ConfigStore(db)
    fake = _FakeRedisClient()
    cache = RuntimeConfigCache(store, l1=L1Cache(), l2=RedisCache(fake))
    sync_config(root=cfg, store=store, cache=None)
    old_bundle = cache.get_bundle()
    assert cache.last_source == SOURCE_SQLITE
    assert f"{L2_PREFIX}bundle:scene1" in fake.data

    settings_path = cfg / "settings.yaml"
    _write(settings_path, _read(settings_path).replace("timeout_seconds: 60", "timeout_seconds: 64"))
    fake.fail_delete = True
    with pytest.raises(ConfigInvalidationError):
        sync_config(root=cfg, store=store, cache=cache)
    # 写库已提交（v2 是 current），Redis 中旧 bundle 仍在，必须报错而不是静默
    row = store.get_current("settings", "global")
    assert row is not None and row.version == 2
    assert f"{L2_PREFIX}settings:global" not in fake.data
    assert f"{L2_PREFIX}bundle:scene1" in fake.data
    assert old_bundle.versions["settings:global"] == "1"

    # Redis 恢复后重跑 config-sync 收敛：删除旧 L2 key，下一次读取得到 v2
    fake.fail_delete = False
    retry = sync_config(root=cfg, store=store, cache=cache)
    assert retry.changed is False
    assert f"{L2_PREFIX}settings:global" not in fake.data
    assert f"{L2_PREFIX}bundle:scene1" not in fake.data
    fresh = cache.get_bundle()
    assert fresh.versions["settings:global"] == "2"
    assert fresh.bundle_hash == retry.bundle_hash
    assert cache.last_source == SOURCE_SQLITE
    assert f"{L2_PREFIX}bundle:scene1" in fake.data
