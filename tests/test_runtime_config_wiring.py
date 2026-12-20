"""运行时配置三级缓存接线测试（Redis L2 接线 + L3 权威 + 空库首启初始化）。

只测离线可重放的接线口径：Redis L2 用内存替身验证调用路径，真实 Redis/DB 同步用
手动脚本验证（tests/conftest.py 已把 REDIS_URL 置空，测试不依赖外部服务）。
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import cli
from app.api import create_app
from app.core.config import load_config
from app.core.config_store import ConfigNotFound, ConfigStore, sync_config
from app.core.runtime_cache import (
    CONFIG_L2_TTL_SECONDS,
    L1Cache,
    NullCache,
    RuntimeConfigCache,
    SOURCE_L1,
    SOURCE_REDIS,
    SOURCE_SQLITE,
    resolve_runtime_bundle,
)
from app.core.settings import REPO_ROOT, load_settings
from app.domain.enums import LLMMode
from app.engine.interview_service import InterviewService
from app.engine.service import ScreeningEngine
from app.providers.llm import MockProvider
from app.skills import build_registry

pytestmark = pytest.mark.unit
REPO_CONFIG = REPO_ROOT / "config"


class _MemL2:
    """内存 L2 替身：记录 get/set/delete 调用并保存缓存载荷。"""

    backend = "redis"
    status = "enabled"

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.ttls: dict[str, float] = {}
        self.gets = 0
        self.sets = 0
        self.deletes: list[str] = []

    def get(self, key: str) -> Any | None:
        self.gets += 1
        return self.data.get(key)

    def set(self, key: str, value: Any, ttl_seconds: float | None = None) -> None:
        self.sets += 1
        self.data[key] = value
        if ttl_seconds is not None:
            self.ttls[key] = float(ttl_seconds)

    def delete(self, key: str) -> bool:
        self.deletes.append(key)
        return self.data.pop(key, None) is not None

    def invalidate_prefix(self, prefix: str) -> int:  # pragma: no cover - 兼容完整 L2 接口
        hits = [k for k in self.data if k.startswith(prefix)]
        for key in hits:
            self.data.pop(key, None)
        return len(hits)


def _settings(tmp_path: Path, *, redis_url: str | None = "redis://localhost:6379/0") -> Any:
    base = load_settings()
    return replace(
        base,
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'recruit.sqlite'}",
        checkpoint_db_path=str(tmp_path / "checkpoints.sqlite"),
        local_object_dir=str(tmp_path / "objects"),
        redis_url=redis_url,
        config_dir=REPO_CONFIG,
        minio_endpoint=None,
        minio_access_key=None,
        minio_secret_key=None,
        milvus_uri=None,
    )


def _row_counts(db_path: str | Path) -> tuple[int, int]:
    conn = sqlite3.connect(str(db_path))
    try:
        items = conn.execute("SELECT COUNT(*) FROM config_items WHERE is_current=1").fetchone()[0]
        snaps = conn.execute("SELECT COUNT(*) FROM config_snapshots").fetchone()[0]
    finally:
        conn.close()
    return int(items), int(snaps)


def _nonzero_business_rows(db_path: str | Path) -> dict[str, int]:
    """返回除配置表外所有业务表中非零行的表名与行数（空库首启应全部为 0）。"""
    conn = sqlite3.connect(str(db_path))
    try:
        names = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        out: dict[str, int] = {}
        for name in names:
            if name in {"config_items", "config_snapshots"}:
                continue
            count = int(conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])
            if count:
                out[name] = count
        return out
    finally:
        conn.close()


def _assert_ttl_in_jitter_range(ttl: float) -> None:
    """L2 TTL 必须落在 CONFIG_L2_TTL_SECONDS 的 1.0–1.2 倍区间。"""
    assert CONFIG_L2_TTL_SECONDS <= ttl <= CONFIG_L2_TTL_SECONDS * 1.2 + 1e-6


def test_resolve_runtime_bundle_bootstraps_l3_then_hits_l2_and_l1(tmp_path: Path, monkeypatch: Any) -> None:
    mem = _MemL2()
    seen_urls: list[str | None] = []

    def _fake_build_l2(url: str | None = None) -> Any:
        seen_urls.append(url)
        return mem if url else NullCache()

    monkeypatch.setattr("app.core.runtime_cache.build_l2_cache", _fake_build_l2)
    settings = _settings(tmp_path)
    db_path = settings.business_db_path

    bundle, cache = resolve_runtime_bundle(settings, business_db_path=db_path)
    assert seen_urls == ["redis://localhost:6379/0"]
    assert cache.last_source == SOURCE_SQLITE
    assert cache.last_key == "bundle:scene1"
    assert _row_counts(db_path) == (5, 1)
    # 空库首启只写配置表，业务表零写入
    assert _nonzero_business_rows(db_path) == {}
    assert mem.data.get("bundle:scene1") is not None
    _assert_ttl_in_jitter_range(mem.ttls["bundle:scene1"])
    assert settings.redis_url is not None  # 仅证明配置被传入；实际连接由真实 Redis 脚本验证

    yaml_bundle = load_config(REPO_CONFIG)
    assert bundle.settings["llm"]["mode"] == yaml_bundle.settings["llm"]["mode"]
    assert len(bundle.rubric["dimensions"]) == len(yaml_bundle.rubric["dimensions"]) == 11
    assert bundle.questions == yaml_bundle.questions
    assert bundle.interview == yaml_bundle.interview
    assert set(bundle.snapshot.versions) == {
        "settings:global",
        "rubric:match_11d",
        "questions:default",
        "interview:default",
        "rubric:resume_taxonomy",
    }
    assert all(str(v) for v in bundle.snapshot.versions.values())
    assert bundle.snapshot.bundle_hash == cache.get_bundle("scene1").bundle_hash

    # 热路径防击穿：L1/L2 命中期间 resolve 不得额外直查 L3 SQLite
    l3_calls: list[tuple[str, ...]] = []
    orig_read_many = ConfigStore.read_current_many

    def _spy_read_many(self: ConfigStore, spec: Any) -> Any:
        l3_calls.append(tuple(spec))
        return orig_read_many(self, spec)

    monkeypatch.setattr(ConfigStore, "read_current_many", _spy_read_many)

    # 同一 cache：L1 命中，不再访问 L2/L3
    gets_before = mem.gets
    l1_bundle, l1_cache = resolve_runtime_bundle(settings, business_db_path=db_path, cache=cache)
    assert l1_cache.last_source == SOURCE_L1
    assert mem.gets == gets_before
    assert l1_bundle.snapshot.bundle_hash == bundle.snapshot.bundle_hash
    assert l3_calls == []

    # 新 cache（新进程模拟）：L1 空 → L2 命中（不是 sqlite），并回填 L1
    l2_bundle, l2_cache = resolve_runtime_bundle(settings, business_db_path=db_path)
    assert l2_cache.last_source == SOURCE_REDIS
    assert l2_bundle.snapshot.bundle_hash == bundle.snapshot.bundle_hash
    assert l3_calls == []
    assert l2_cache.l1.get("bundle:scene1") is not None
    gets_after_l2 = mem.gets
    l1_again, cache_again = resolve_runtime_bundle(settings, business_db_path=db_path, cache=l2_cache)
    assert cache_again.last_source == SOURCE_L1
    assert gets_after_l2 == mem.gets
    assert l1_again.snapshot.bundle_hash == bundle.snapshot.bundle_hash
    assert l3_calls == []


def test_yaml_change_without_config_sync_is_not_visible_until_synced(
    tmp_path: Path, monkeypatch: Any
) -> None:
    mem = _MemL2()
    monkeypatch.setattr(
        "app.core.runtime_cache.build_l2_cache",
        lambda url=None: mem if url else NullCache(),
    )
    cfg_copy = tmp_path / "config"
    shutil.copytree(REPO_CONFIG, cfg_copy)
    settings = _settings(tmp_path)
    settings = replace(settings, config_dir=cfg_copy)
    db_path = settings.business_db_path

    bundle1, _ = resolve_runtime_bundle(settings, business_db_path=db_path)
    assert bundle1.settings["llm"]["max_retries"] == 2
    assert _row_counts(db_path) == (5, 1)

    # 只改 YAML、不 sync：不清 L2，新 cache（空 L1）命中 L2 旧 bundle，仍是旧值；
    # L3 是唯一权威，未写库的 YAML 修改不得生效（不允许测试清空缓存掩盖失效）
    yaml_path = cfg_copy / "settings.yaml"
    text = yaml_path.read_text(encoding="utf-8")
    assert "max_retries: 2" in text
    yaml_path.write_text(text.replace("max_retries: 2", "max_retries: 7", 1), encoding="utf-8")
    assert "bundle:scene1" in mem.data
    bundle2, cache2 = resolve_runtime_bundle(settings, business_db_path=db_path)
    assert cache2.last_source == SOURCE_REDIS
    assert bundle2.settings["llm"]["max_retries"] == 2
    assert bundle2.snapshot.bundle_hash == bundle1.snapshot.bundle_hash

    # 显式 config-sync：写库后失效缓存；新 cache 从 L3 读到新值
    store = ConfigStore(db_path)
    sync_cache = RuntimeConfigCache(store, l1=L1Cache(), l2=mem)
    expected_keys = {
        "settings:global",
        "rubric:match_11d",
        "questions:default",
        "interview:default",
        "rubric:resume_taxonomy",
        "bundle:scene1",
    }
    assert "bundle:scene1" in mem.data  # sync 前 L2 有旧 bundle
    result = sync_config(root=cfg_copy, store=store, cache=sync_cache)
    assert result.changed is True
    assert result.bundle_hash != bundle1.snapshot.bundle_hash
    assert expected_keys.issubset(set(result.invalidated_keys))
    # config-sync 必须真的删除 L2 配置项与 bundle key（不允许测试清空掩盖失效）
    assert expected_keys.issubset(set(mem.deletes))
    assert "bundle:scene1" not in mem.data
    bundle3, cache3 = resolve_runtime_bundle(settings, business_db_path=db_path)
    assert cache3.last_source == SOURCE_SQLITE
    assert bundle3.settings["llm"]["max_retries"] == 7
    assert bundle3.snapshot.bundle_hash == result.snapshot.bundle_hash
    _assert_ttl_in_jitter_range(mem.ttls["bundle:scene1"])
    # 第二个新 cache：L2 已回填新 bundle，命中 redis 且 hash 一致
    bundle4, cache4 = resolve_runtime_bundle(settings, business_db_path=db_path)
    assert cache4.last_source == SOURCE_REDIS
    assert bundle4.settings["llm"]["max_retries"] == 7
    assert bundle4.snapshot.bundle_hash == result.snapshot.bundle_hash
    # 旧 bundle 已冻结，不受后续写入影响
    assert bundle1.settings["llm"]["max_retries"] == 2


def test_stale_l2_and_l1_bundle_missing_taxonomy_self_heals_from_l3(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """S1-b P2-1：配置 4→5 升级后旧 4 项 bundle（L2 缓存）必须自愈，不得卡死。"""
    from app.core.runtime_cache import _bundle_from_objects, _bundle_to_cache_payload

    mem = _MemL2()
    monkeypatch.setattr(
        "app.core.runtime_cache.build_l2_cache",
        lambda url=None: mem if url else NullCache(),
    )
    settings = _settings(tmp_path)
    db_path = settings.business_db_path
    bundle, cache = resolve_runtime_bundle(settings, business_db_path=db_path)
    fresh = cache.get_bundle("scene1")
    assert "rubric:resume_taxonomy" in fresh.items

    # 伪造配置 4→5 升级前的旧 4 项 bundle 放入 L2（缺 rubric:resume_taxonomy）
    stale = _bundle_from_objects(
        "scene1",
        {k: v for k, v in fresh.items.items() if k != "rubric:resume_taxonomy"},
    )
    assert "rubric:resume_taxonomy" not in stale.items
    mem.data["bundle:scene1"] = _bundle_to_cache_payload(stale)

    calls: list[tuple[str, ...]] = []
    orig_read_many = ConfigStore.read_current_many

    def _spy_read_many(self: ConfigStore, spec: Any) -> Any:
        calls.append(tuple(spec))
        return orig_read_many(self, spec)

    monkeypatch.setattr(ConfigStore, "read_current_many", _spy_read_many)

    # 新实例（空 L1）：L2 旧 4 项被识别为过期并删除，回源 L3 重建 5 项 bundle 并回填 L2
    healed_bundle, healed_cache = resolve_runtime_bundle(settings, business_db_path=db_path)
    assert healed_cache.last_source == SOURCE_SQLITE
    assert healed_cache.last_key == "bundle:scene1"
    assert healed_bundle.taxonomy["schema_version"] == "resume-taxonomy-v1"
    assert healed_bundle.snapshot.bundle_hash == bundle.snapshot.bundle_hash
    assert len(calls) == 1
    assert "bundle:scene1" in mem.deletes
    rebuilt = _bundle_from_cache_payload_local(mem.data["bundle:scene1"])
    assert "rubric:resume_taxonomy" in rebuilt.items and len(rebuilt.items) == 5

    # 下一个新实例：L2 已是新 5 项 bundle，命中 redis 且不再访问 L3
    l2_bundle, l2_cache = resolve_runtime_bundle(settings, business_db_path=db_path)
    assert l2_cache.last_source == SOURCE_REDIS
    assert l2_bundle.snapshot.bundle_hash == bundle.snapshot.bundle_hash
    assert len(calls) == 1

    # L1 中旧 4 项 bundle 同样视为过期：删除 L1 后从已修复的 L2 命中，不访问 L3
    stale_cache = RuntimeConfigCache(ConfigStore(db_path), l1=L1Cache(), l2=mem)
    stale_cache.l1.set("bundle:scene1", stale, ttl_seconds=60.0)
    l1_healed, l1_cache_after = resolve_runtime_bundle(
        settings, business_db_path=db_path, cache=stale_cache
    )
    assert l1_cache_after.last_source == SOURCE_REDIS
    assert l1_healed.snapshot.bundle_hash == bundle.snapshot.bundle_hash
    assert len(calls) == 1


def _bundle_from_cache_payload_local(payload: Any) -> Any:
    from app.core.runtime_cache import _bundle_from_cache_payload

    return _bundle_from_cache_payload(payload)


def test_partial_config_items_fail_closed(tmp_path: Path, monkeypatch: Any) -> None:
    mem = _MemL2()
    monkeypatch.setattr(
        "app.core.runtime_cache.build_l2_cache",
        lambda url=None: mem if url else NullCache(),
    )
    settings = _settings(tmp_path)
    db_path = settings.business_db_path
    store = ConfigStore(db_path)
    sync_config(root=REPO_CONFIG, store=store)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("DELETE FROM config_items WHERE kind != 'settings'")
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(ConfigNotFound):
        resolve_runtime_bundle(settings, business_db_path=db_path)


def test_engine_and_interview_service_resolve_runtime_bundle(
    tmp_path: Path, monkeypatch: Any
) -> None:
    mem = _MemL2()
    monkeypatch.setattr(
        "app.core.runtime_cache.build_l2_cache",
        lambda url=None: mem if url else NullCache(),
    )
    settings = _settings(tmp_path)
    engine = ScreeningEngine(settings, provider=MockProvider(), registry=build_registry())
    assert set(engine.bundle.snapshot.versions) == {
        "settings:global",
        "rubric:match_11d",
        "questions:default",
        "interview:default",
        "rubric:resume_taxonomy",
    }
    assert engine.bundle.root == REPO_CONFIG
    assert _row_counts(settings.business_db_path) == (5, 1)
    assert engine.config_cache is not None

    async def _open_and_close_engine() -> None:
        async with engine as opened:
            assert opened.store is not None

    asyncio.run(_open_and_close_engine())

    service = InterviewService(settings, provider=MockProvider())
    assert service.bundle.root == REPO_CONFIG
    assert "interview:default" in service.bundle.snapshot.versions
    assert isinstance(service.provider, MockProvider)
    assert service.config_cache is not None
    assert service.bundle.snapshot.bundle_hash == engine.bundle.snapshot.bundle_hash


def test_null_cache_when_redis_not_configured_and_unreachable(
    tmp_path: Path, monkeypatch: Any, caplog: Any
) -> None:
    # 1) 未配置 REDIS_URL：显式 NullCache + 日志 l2=disabled，仍从 L3 读到配置
    no_redis = _settings(tmp_path / "no_redis", redis_url=None)
    no_redis = replace(no_redis, config_dir=REPO_CONFIG)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app.core.runtime_cache"):
        bundle, cache = resolve_runtime_bundle(
            no_redis, business_db_path=no_redis.business_db_path
        )
    assert isinstance(cache.l2, NullCache)
    assert cache.l2.backend == "null" and cache.l2.status == "disabled"
    assert cache.last_source == SOURCE_SQLITE
    assert bundle.settings["llm"]["max_retries"] == 2
    assert any("l2=disabled" in r.getMessage() for r in caplog.records)

    # 2) Redis 不可达（带密码 URL）：回退 NullCache，日志脱敏不泄露密码，仍回源 sqlite
    import redis

    dead = SimpleNamespace(ping_calls=0, closed=False)

    class _DeadRedis:
        def ping(self) -> bool:
            dead.ping_calls += 1
            raise TimeoutError("connect timeout")

        def close(self) -> None:
            dead.closed = True

    monkeypatch.setattr(
        redis.Redis,
        "from_url",
        staticmethod(lambda url, **kwargs: _DeadRedis()),
    )
    bad_settings = _settings(
        tmp_path / "bad_redis",
        redis_url="redis://:supersecret@127.0.0.1:6399/0",
    )
    bad_settings = replace(bad_settings, config_dir=REPO_CONFIG)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="app.core.runtime_cache"):
        bundle2, cache2 = resolve_runtime_bundle(
            bad_settings, business_db_path=bad_settings.business_db_path
        )
    assert isinstance(cache2.l2, NullCache)
    assert cache2.last_source == SOURCE_SQLITE
    assert bundle2.settings["llm"]["max_retries"] == 2
    messages = [r.getMessage() for r in caplog.records]
    assert any("l2=disabled" in m for m in messages)
    assert any("127.0.0.1:6399/0" in m for m in messages)
    assert all("supersecret" not in m for m in messages)
    assert dead.ping_calls == 1 and dead.closed is True


def test_health_exposes_config_cache_without_external_access(
    tmp_path: Path, monkeypatch: Any
) -> None:
    mem = _MemL2()
    monkeypatch.setattr(
        "app.core.runtime_cache.build_l2_cache",
        lambda url=None: mem if url else NullCache(),
    )
    settings = _settings(tmp_path)
    application = create_app(
        settings,
        provider=MockProvider(),
        registry=build_registry(),
        frontend_dist_dir=tmp_path / "dist",
    )
    with TestClient(application) as client:
        cache = application.state.config_cache
        assert cache is not None

        # health 不得访问 L2/L3 或触发外部服务：把 L2 读写改成爆炸替身
        def _boom(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("health 不应访问外部缓存/服务")

        mem.get = _boom  # type: ignore[method-assign]
        mem.set = _boom  # type: ignore[method-assign]
        resp = client.get("/api/health")
        assert resp.status_code == 200, resp.text[:300]
        data = resp.json()["data"]
        info = data["config_cache"]
        assert set(info) == {"l2_backend", "l2_status", "last_source", "last_key", "degraded"}
        assert info["l2_backend"] == "redis"
        assert info["l2_status"] == "enabled"
        assert info["last_source"] in {SOURCE_L1, SOURCE_SQLITE, SOURCE_REDIS}
        assert info["last_key"] == "bundle:scene1"
        assert info["degraded"] is False
        text = resp.text
        assert "redis://" not in text and "localhost" not in text
        assert str(tmp_path) not in text


def test_health_config_cache_marks_null_degraded(tmp_path: Path) -> None:
    settings = _settings(tmp_path, redis_url=None)
    application = create_app(
        settings,
        provider=MockProvider(),
        registry=build_registry(),
        frontend_dist_dir=tmp_path / "dist",
    )
    with TestClient(application) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        info = resp.json()["data"]["config_cache"]
        assert info["l2_backend"] == "null"
        assert info["l2_status"] == "disabled"
        assert info["degraded"] is True
        assert info["last_key"] == "bundle:scene1"


def test_api_cli_interview_service_bundle_hash_consistent(
    tmp_path: Path, monkeypatch: Any
) -> None:
    mem = _MemL2()
    monkeypatch.setattr(
        "app.core.runtime_cache.build_l2_cache",
        lambda url=None: mem if url else NullCache(),
    )
    settings = _settings(tmp_path / "api")
    application = create_app(
        settings,
        provider=MockProvider(),
        registry=build_registry(),
        frontend_dist_dir=tmp_path / "dist",
    )
    with TestClient(application):
        engine = application.state.engine
        service = application.state.interview_service
        cache = application.state.config_cache
        hashes = {
            engine.bundle.snapshot.bundle_hash,
            service.bundle.snapshot.bundle_hash,
            cache.get_bundle("scene1").bundle_hash,
        }
        assert len(hashes) == 1
        expected_hash = next(iter(hashes))

    # CLI demo 同样经 resolve_runtime_bundle 解析到同一 bundle_hash
    args = cli._build_parser().parse_args(
        [
            "demo",
            "--data-dir",
            str(tmp_path / "cli-demo"),
            "--decision",
            "通过",
            "--reason",
            "S0 一致性测试",
        ]
    )
    code, summary = asyncio.run(cli._run_demo(args))
    assert code == 0, summary
    assert summary["snapshot_hash"] == expected_hash
