"""配置三级缓存与 config-sync 验收测试（P0-G2-1 / P0-G2-2 / P0-G2-3 / P0-G2-4 / P0-G2-5 / CFG-01..25）。"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from app.core.config import (
    ConfigError,
    ConfigNotFound,
    load_config,
    validate_interview_config,
    validate_questions_config,
    validate_rubric,
    validate_settings_config,
)
from app.core.config_store import (
    BUNDLE_SPECS,
    ConfigInvalidationError,
    ConfigNotCacheableError,
    ConfigStore,
    ConfigStoreError,
    ConfigSyncError,
    compute_bundle_hash,
    compute_snapshot_hash,
    prepare_items,
    sync_config,
)
from app.core.immutable import FrozenDict, thaw
from app.core.redaction import REDACTED
from app.core.runtime_cache import (
    L1Cache,
    L2_DISABLED,
    NullCache,
    RuntimeConfigCache,
    SOURCE_L1,
    SOURCE_REDIS,
    SOURCE_SQLITE,
    build_l2_cache,
)
from app.domain.models import ConfigSnapshot

pytestmark = [pytest.mark.m0_contract]

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_SRC = REPO_ROOT / "config"


# --------------------------------------------------------------------------- #
# 测试辅助函数
# --------------------------------------------------------------------------- #
def _copy_config(tmp_path: Path, name: str = "config") -> Path:
    dst = tmp_path / name
    shutil.copytree(CONFIG_SRC, dst)
    return dst


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="")


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("REDIS_URL", "CONFIG_DIR", "DATABASE_URL", "LLM_MODE", "LLM_API_KEY"):
        env.pop(key, None)
    # 用显式空值挡住仓库 .env 的同名键注入，保证子进程测试默认 L2 关闭 / Mock 模式
    env["REDIS_URL"] = ""
    env["LLM_MODE"] = ""
    env["LLM_API_KEY"] = ""
    env["PYTHONIOENCODING"] = "utf-8"
    if extra:
        env.update(extra)
    return env


def _run_cli(*args: str, env: dict[str, str] | None = None, module: bool = False) -> subprocess.CompletedProcess:
    if module:
        cmd = [sys.executable, "-m", "app.cli", "config-sync", *args]
    else:
        cmd = [sys.executable, str(REPO_ROOT / "scripts" / "config_sync.py"), *args]
    return subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        env=_clean_env(env),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def _rows(db: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(str(db))
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


class _SpyStore:
    """统计对 L3 的访问次数，用于验证 L1 命中不查 L3。"""

    def __init__(self, inner: ConfigStore) -> None:
        self.inner = inner
        self.get_current_calls = 0
        self.read_current_many_calls = 0

    def get_current(self, kind: str, logical_key: str):
        self.get_current_calls += 1
        return self.inner.get_current(kind, logical_key)

    def read_current_many(self, keys):
        self.read_current_many_calls += 1
        return self.inner.read_current_many(keys)

    def record_snapshot(self, *args, **kwargs):
        return self.inner.record_snapshot(*args, **kwargs)


class _FakeL2:
    """最小 L2 替身（M1 接真实 Redis 前验证回填/命中语义）。"""

    backend = "fake"
    status = "enabled"

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.set_calls: list[tuple[str, int]] = []

    def get(self, key: str):
        return self.data.get(key)

    def set(self, key: str, value, ttl_seconds: int = 0) -> None:
        self.data[key] = value
        self.set_calls.append((key, ttl_seconds))

    def delete(self, key: str) -> bool:
        return self.data.pop(key, None) is not None


# --------------------------------------------------------------------------- #
# config.py 校验边界（CFG-04 / CFG-05 / CFG-06 / CFG-10）
# --------------------------------------------------------------------------- #
@pytest.mark.unit
def test_config_missing_required_file_is_fail_closed(tmp_path):
    cfg = _copy_config(tmp_path)
    (cfg / "interview.yaml").unlink()
    with pytest.raises(ConfigNotFound, match="interview.yaml"):
        load_config(cfg)


@pytest.mark.unit
def test_config_missing_required_rubric_fail_closed(tmp_path):
    cfg = _copy_config(tmp_path)
    shutil.rmtree(cfg / "rubrics")
    with pytest.raises(ConfigNotFound, match="match_11d.yaml"):
        load_config(cfg)


@pytest.mark.unit
@pytest.mark.parametrize(
    "mutator,expect_word",
    [
        (lambda t: t.replace("version: \"0.1.0\"", "", 1), "version"),
        (lambda t: t.replace("min_questions: 10", "min_questions: 0"), "min_questions"),
        (lambda t: t.replace("supplement_rounds_max: 2", "supplement_rounds_max: 3"), "supplement_rounds_max"),
        (lambda t: t.replace("jaccard_threshold: 0.85", "jaccard_threshold: 1.5"), "jaccard_threshold"),
        (lambda t: t.replace("follow_ups_min: 2", "follow_ups_min: 4"), "follow_ups"),
        (lambda t: t.replace("jaccard_threshold: 0.85", "jaccard_threshold: 0.85\n  jaccard_threshold: 0.9"), "重复 key"),
        (lambda t: t.replace("version: \"0.1.0\"", "version: \"0.1.0\"\nversion: \"0.2.0\"", 1), "重复 key"),
        (lambda t: "  bad: [unclosed\n", "YAML"),
    ],
)
def test_questions_config_invalid_rejected_with_location(tmp_path, mutator, expect_word):
    cfg = _copy_config(tmp_path)
    path = cfg / "questions.yaml"
    _write(path, mutator(_read(path)))
    with pytest.raises(ConfigError) as ei:
        load_config(cfg)
    msg = str(ei.value)
    assert expect_word in msg or "questions.yaml" in msg
    if expect_word not in ("重复 key", "YAML"):
        assert "questions" in msg or expect_word in msg


@pytest.mark.unit
@pytest.mark.parametrize(
    "mutator,expect_word",
    [
        (lambda t: "", "不能为空文件"),
        (lambda t: "# only comment\n", "解析为空"),
        (lambda t: "null\n", "解析为空"),
        (lambda t: "- 1\n- 2\n", "mapping"),
        (lambda t: t.replace("follow_up_per_question_max: 2", "follow_up_per_question_max: 3"), "follow_up_per_question_max"),
        (lambda t: t.replace('persona_scope: "compose_reply_only"', 'persona_scope: "free"'), "persona_scope"),
        (lambda t: t.replace("follow_up_actions: [follow_up, probe_evidence, challenge_contradiction]", "follow_up_actions: [follow_up, not_in_actions]"), "follow_up_actions"),
        (lambda t: t.replace("  - probe_evidence\n", "", 1), "follow_up_actions"),
        (lambda t: t.replace("hr_decide_options: [通过, 待定, 淘汰]", "hr_decide_options: [通过, 待定]"), "hr_decide_options"),
        (lambda t: t.replace("follow_up_per_question_max: 2", "follow_up_per_question_max: -1"), "follow_up_per_question_max"),
    ],
)
def test_interview_config_invalid_rejected(tmp_path, mutator, expect_word):
    cfg = _copy_config(tmp_path)
    path = cfg / "interview.yaml"
    _write(path, mutator(_read(path)))
    with pytest.raises(ConfigError) as ei:
        load_config(cfg)
    assert expect_word in str(ei.value)


@pytest.mark.unit
@pytest.mark.parametrize(
    "mutator,expect_word",
    [
        (lambda t: t.replace('mode: "mock"', 'mode: "turbo"'), "settings.llm.mode"),
        (lambda t: t.replace("timeout_seconds: 60", "timeout_seconds: 0"), "timeout_seconds"),
        (lambda t: t.replace("allow_real_fallback: false", "allow_real_fallback: true"), "allow_real_fallback"),
        (lambda t: t.replace('backend: "null"', 'backend: "memcached"'), "cache.l2"),
        (lambda t: t.replace("rrf_k: 60", "rrf_k: 0"), "rrf_k"),
    ],
)
def test_settings_config_invalid_rejected(tmp_path, mutator, expect_word):
    cfg = _copy_config(tmp_path)
    path = cfg / "settings.yaml"
    _write(path, mutator(_read(path)))
    with pytest.raises(ConfigError) as ei:
        load_config(cfg)
    assert expect_word in str(ei.value)


@pytest.mark.unit
def test_settings_secret_field_rejected_without_echoing_value(tmp_path):
    cfg = _copy_config(tmp_path)
    path = cfg / "settings.yaml"
    raw = _read(path)
    raw = raw.replace("llm:\n", 'llm:\n  Api_Key: "sk-ULTRA-SECRET-XYZ"\n', 1)
    _write(path, raw)
    with pytest.raises(ConfigError) as ei:
        load_config(cfg)
    msg = str(ei.value)
    assert "密钥类字段" in msg
    assert "llm.Api_Key" in msg
    assert "sk-ULTRA-SECRET-XYZ" not in msg


@pytest.mark.unit
def test_settings_nested_secret_rejected(tmp_path):
    cfg = _copy_config(tmp_path)
    path = cfg / "settings.yaml"
    _write(path, _read(path).replace("storage:\n", 'storage:\n  password: "hunter2"\n', 1))
    with pytest.raises(ConfigError) as ei:
        load_config(cfg)
    assert "storage.password" in str(ei.value) or "password" in str(ei.value)
    assert "hunter2" not in str(ei.value)


@pytest.mark.unit
@pytest.mark.parametrize(
    "weight_text,expect",
    [
        ("weight: 18", "99.999"),  # 合计 99.999 -> 必须为 100
        ("weight: 18", "100.001"),
        ("weight: 18", "-1"),
        ("weight: 18", '"18"'),
        ("weight: 18", "true"),
        ("weight: 18", ".nan"),
        ("weight: 18", ".inf"),
    ],
)
def test_rubric_weight_edges_rejected(tmp_path, weight_text, expect):
    """DOM-04：仅各维 >=0 且合计恰 100 通过；其余拒绝且错误含字段定位。"""
    cfg = _copy_config(tmp_path)
    path = cfg / "rubrics" / "match_11d.yaml"
    text = _read(path)
    lines = text.splitlines()
    replaced = False
    for i, line in enumerate(lines):
        if "weight: 18" in line and not replaced:
            old_indent = line[: len(line) - len(line.lstrip())]
            new_value = {
                "99.999": "17.999",
                "100.001": "18.001",
                "-1": "-1",
                '"18"': '"18"',
                "true": "true",
                ".nan": ".nan",
                ".inf": ".inf",
            }[expect]
            lines[i] = f"{old_indent}weight: {new_value}"
            replaced = True
            break
    assert replaced
    _write(path, "\n".join(lines) + "\n")
    with pytest.raises(ConfigError) as ei:
        load_config(cfg)
    msg = str(ei.value)
    assert "match_11d" in msg or "weight" in msg or "权重" in msg
    if expect in ("99.999", "100.001"):
        assert "权重合计必须为 100" in msg
        assert expect in msg
    else:
        assert "weight" in msg or "d" in msg


@pytest.mark.unit
def test_rubric_zero_weight_and_missing_or_extra_dimension(tmp_path):
    """DOM-04：0 权重允许（合计仍 100）；缺维/多一维拒绝。"""
    cfg = _copy_config(tmp_path)
    rubric_path = cfg / "rubrics" / "match_11d.yaml"
    rubric = __import__("yaml").safe_load(_read(rubric_path))
    # 0 权重合法：把 d11 权重 8 改为 0，并把另一维加 8 保持合计 100
    for d in rubric["dimensions"]:
        if d["id"] == "d11":
            d["weight"] = 0
        if d["id"] == "d01":
            d["weight"] = 26
    validate_rubric(rubric)
    # 缺一维
    missing = __import__("copy").deepcopy(rubric)
    missing["dimensions"] = missing["dimensions"][:-1]
    with pytest.raises(ConfigError) as ei:
        validate_rubric(missing)
    assert "11" in str(ei.value) or "缺失" in str(ei.value) or "数量" in str(ei.value) or "dimension" in str(ei.value)
    # 多一维
    extra = __import__("copy").deepcopy(rubric)
    d = dict(extra["dimensions"][0])
    d["id"] = "d99"
    extra["dimensions"].append(d)
    with pytest.raises(ConfigError):
        validate_rubric(extra)
    # 权重不是数值/越界直接单测
    bad = __import__("copy").deepcopy(rubric)
    for d in bad["dimensions"]:
        if d["id"] == "d01":
            d["weight"] = "26"
    with pytest.raises(ConfigError) as ei2:
        validate_rubric(bad)
    assert "d01" in str(ei2.value)


@pytest.mark.unit
def test_validators_are_importable_and_small_sample_passes():
    """A-05：运行时 loader 不以 3 JD x 10-15 阻塞小样本。"""
    bundle = load_config()
    validate_rubric(thaw(bundle.rubric))
    validate_questions_config(thaw(bundle.questions), rubric=thaw(bundle.rubric))
    validate_interview_config(thaw(bundle.interview))
    validate_settings_config(thaw(bundle.settings))
    assert bundle.settings["version"] == "0.1.0"


# --------------------------------------------------------------------------- #
# config_store + RuntimeConfigCache 缓存契约测试（CFG-01..03 / CFG-12 / CFG-15..20 / CFG-25）
# --------------------------------------------------------------------------- #
@pytest.mark.integration
def test_sync_first_second_change_versions_and_current_rows(tmp_path):
    cfg = _copy_config(tmp_path)
    db = tmp_path / "biz" / "recruit.sqlite"
    store = ConfigStore(db)
    cache = RuntimeConfigCache(store, l1=L1Cache(), l2=NullCache())
    r1 = sync_config(root=cfg, store=store, cache=cache)
    assert r1.changed is True
    assert {s.key for s in r1.items} == {
        "settings:global",
        "rubric:match_11d",
        "questions:default",
        "interview:default",
        "rubric:resume_taxonomy",
    }
    assert all(s.action == "inserted" and s.version == 1 for s in r1.items)
    rows = _rows(db, "SELECT kind, logical_key, version, is_current FROM config_items ORDER BY kind")
    assert len(rows) == 5 and all(r[3] == 1 and r[2] == 1 for r in rows)
    snap = cache.get_bundle()
    assert snap.bundle_hash == r1.bundle_hash
    assert snap.versions == {
        "interview:default": "1",
        "questions:default": "1",
        "rubric:match_11d": "1",
        "rubric:resume_taxonomy": "1",
        "settings:global": "1",
    }

    # 重复 sync：幂等，不增版本/不增审计行/exit 0
    r2 = sync_config(root=cfg, store=store, cache=cache)
    assert r2.changed is False
    assert all(s.action == "unchanged" and s.version == 1 for s in r2.items)
    assert r2.audit_snapshot_id == ""
    assert len(_rows(db, "SELECT 1 FROM config_items")) == 5
    assert len(_rows(db, "SELECT 1 FROM config_snapshots")) == 1

    # 改字段：可被 bundle 感知的 settings.timeout_seconds
    settings_path = cfg / "settings.yaml"
    _write(settings_path, _read(settings_path).replace("timeout_seconds: 60", "timeout_seconds: 61"))
    old_bundle = cache.get_bundle()
    r3 = sync_config(root=cfg, store=store, cache=cache)
    assert r3.changed is True
    assert r3.bundle_hash != r1.bundle_hash
    changed = {s.key: s for s in r3.items if s.action == "updated"}
    assert set(changed) == {"settings:global"}
    assert changed["settings:global"].version == 2
    assert changed["settings:global"].previous_version == 1
    # 旧版本行保留为 is_current=0；全表每个 (kind, logical_key) 恰一行 current=1
    cur = _rows(
        db,
        "SELECT kind, logical_key, version FROM config_items WHERE is_current=1 ORDER BY kind",
    )
    assert cur == [
        ("interview", "default", 1),
        ("questions", "default", 1),
        ("rubric", "match_11d", 1),
        ("rubric", "resume_taxonomy", 1),
        ("settings", "global", 2),
    ]
    old_settings = _rows(
        db, "SELECT version, is_current FROM config_items WHERE kind='settings' AND logical_key='global' ORDER BY version"
    )
    assert old_settings == [(1, 0), (2, 1)]
    assert len(_rows(db, "SELECT 1 FROM config_items WHERE is_current=1")) == 5
    assert len(_rows(db, "SELECT 1 FROM config_items")) == 6
    assert len(_rows(db, "SELECT 1 FROM config_snapshots")) == 2
    # 运行中的旧快照不受影响
    assert old_bundle.versions["settings:global"] == "1"
    assert old_bundle.items["settings:global"].value["llm"]["timeout_seconds"] == 60
    new_bundle = cache.get_bundle()
    assert new_bundle.versions["settings:global"] == "2"
    assert new_bundle.items["settings:global"].value["llm"]["timeout_seconds"] == 61
    assert new_bundle.bundle_hash == r3.bundle_hash


@pytest.mark.integration
def test_invalid_config_does_not_write_or_switch_current(tmp_path):
    cfg = _copy_config(tmp_path)
    db = tmp_path / "recruit.sqlite"
    store = ConfigStore(db)
    cache = RuntimeConfigCache(store, l1=L1Cache(), l2=NullCache())
    sync_config(root=cfg, store=store, cache=cache)
    before_items = _rows(db, "SELECT kind, logical_key, version, is_current, sha256 FROM config_items ORDER BY kind, version")
    before_snaps = _rows(db, "SELECT snapshot_id FROM config_snapshots")

    # 非法 YAML
    qpath = cfg / "questions.yaml"
    good_q = _read(qpath)
    _write(qpath, "min_questions: [unclosed\n")
    with pytest.raises(ConfigError):
        sync_config(root=cfg, store=store, cache=cache)
    # schema 非法（权重合计 99.999）
    _write(qpath, good_q)
    rpath = cfg / "rubrics" / "match_11d.yaml"
    good_r = _read(rpath)
    _write(rpath, good_r.replace("weight: 18", "weight: 17.999", 1))
    with pytest.raises(ConfigError):
        sync_config(root=cfg, store=store, cache=cache)
    # 密钥注入
    _write(rpath, good_r)
    spath = cfg / "settings.yaml"
    good_s = _read(spath)
    _write(spath, good_s.replace("llm:\n", 'llm:\n  api_key: "sk-LEAK-999"\n', 1))
    with pytest.raises(ConfigError) as ei:
        sync_config(root=cfg, store=store, cache=cache)
    assert "sk-LEAK-999" not in str(ei.value)
    _write(spath, good_s)

    after_items = _rows(db, "SELECT kind, logical_key, version, is_current, sha256 FROM config_items ORDER BY kind, version")
    assert after_items == before_items
    assert _rows(db, "SELECT snapshot_id FROM config_snapshots") == before_snaps
    assert len(after_items) == 5
    assert all(r[2] == 1 and r[3] == 1 for r in after_items)
    # 旧缓存仍可用（写库未发生、未切换）
    assert cache.get_bundle().versions["settings:global"] == "1"


@pytest.mark.unit
def test_l1_hit_skips_l3_and_returns_same_frozen_object():
    store = ConfigStore(":memory:")  # 不使用：只做 spy 断言前不触达 L3
    # 用临时文件库写入种子
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "b.sqlite"
        real = ConfigStore(db)
        sync_config(db_path=db, store=real, cache=None, root=CONFIG_SRC)
        spy = _SpyStore(real)
        cache = RuntimeConfigCache(spy, l1=L1Cache(), l2=NullCache())
        bundle1 = cache.get_bundle()
        assert cache.last_source == SOURCE_SQLITE
        assert spy.read_current_many_calls == 1
        l3_calls = spy.read_current_many_calls
        bundle2 = cache.get_bundle()
        assert cache.last_source == SOURCE_L1
        assert bundle2 is bundle1
        assert spy.read_current_many_calls == l3_calls  # L1 命中不访问 L3
        # 单对象：L1 命中不访问 get_current
        obj1 = cache.get_object("settings", "global")
        l3_obj = spy.get_current_calls
        obj2 = cache.get_object("settings", "global")
        assert cache.last_source == SOURCE_L1
        assert obj2 is obj1
        assert spy.get_current_calls == l3_obj


@pytest.mark.unit
def test_l3_hit_backfills_l1_and_l2_then_l2_hit_backfills_l1(tmp_path):
    db = tmp_path / "b.sqlite"
    store = ConfigStore(db)
    sync_config(root=CONFIG_SRC, store=store, cache=None)
    fake_l2 = _FakeL2()
    cache1 = RuntimeConfigCache(store, l1=L1Cache(), l2=fake_l2)
    b1 = cache1.get_bundle()
    assert cache1.last_source == SOURCE_SQLITE
    assert "bundle:scene1" in fake_l2.data
    assert len(cache1.l1) == 1
    # L2 TTL 基准 30 天，叠加 0–20% jitter
    l2_ttl = fake_l2.set_calls[-1][1]
    assert 30 * 24 * 3600 <= l2_ttl <= 30 * 24 * 3600 * 1.2

    cache2 = RuntimeConfigCache(store, l1=L1Cache(), l2=fake_l2)
    b2 = cache2.get_bundle()
    assert cache2.last_source == SOURCE_REDIS  # L2 命中
    assert b2.bundle_hash == b1.bundle_hash
    assert len(cache2.l1) == 1  # 回填 L1
    b3 = cache2.get_bundle()
    assert cache2.last_source == SOURCE_L1
    assert b3 is b2


@pytest.mark.unit
def test_l1_ttl_and_jitter_bounds():
    now = [0.0]
    l1 = L1Cache(ttl_seconds=10, clock=lambda: now[0])
    l1.set("k", "v")
    assert l1.get("k") == "v"
    now[0] = 10.0
    assert l1.get("k") is None
    assert len(l1) == 0

    class FixedRng:
        def __init__(self, v):
            self.v = v

        def uniform(self, a, b):
            assert a == 0.0 and b == 0.2
            return self.v

    cache_low = RuntimeConfigCache(ConfigStore(":memory:"), l1=L1Cache(), l2=NullCache(), l1_ttl=180.0, rng=FixedRng(0.0))
    cache_high = RuntimeConfigCache(ConfigStore(":memory:"), l1=L1Cache(), l2=NullCache(), l1_ttl=180.0, rng=FixedRng(0.2))
    assert cache_low._next_l1_ttl() == pytest.approx(180.0)
    assert cache_high._next_l1_ttl() == pytest.approx(216.0)


@pytest.mark.unit
def test_lru_eviction_and_l1_cache_bound():
    l1 = L1Cache(max_items=2)
    l1.set("a", 1)
    l1.set("b", 2)
    assert l1.get("a") == 1  # a 变为最近使用
    l1.set("c", 3)  # 淘汰最旧的 b
    assert l1.get("b") is None
    assert l1.get("a") == 1 and l1.get("c") == 3
    assert len(l1) == 2


@pytest.mark.unit
def test_nullcache_disabled_and_logged(caplog):
    with caplog.at_level(logging.INFO, logger="app.core.runtime_cache"):
        l2 = build_l2_cache(None)
    assert isinstance(l2, NullCache)
    assert l2.backend == "null" and l2.status == L2_DISABLED
    assert any("l2=disabled" in r.getMessage() for r in caplog.records)
    assert l2.get("x") is None
    assert l2.delete("x") is False


@pytest.mark.unit
def test_config_not_found_and_whitelist_and_key_validation(tmp_path):
    db = tmp_path / "empty.sqlite"
    store = ConfigStore(db)
    cache = RuntimeConfigCache(store, l1=L1Cache(), l2=NullCache())
    with pytest.raises(ConfigNotFound):
        cache.get_bundle("scene1")
    with pytest.raises(ConfigNotFound):
        cache.get_object("settings", "global")
    with pytest.raises(ConfigNotFound):
        cache.get_bundle("unknown_bundle")

    # 业务真源/运行态/PII/密钥 kind 一律禁止进入配置缓存
    for kind in (
        "hr_decisions",
        "candidates",
        "interviews",
        "interview_messages",
        "match_reports",
        "question_sets",
        "outbox",
        "documents",
        "secret",
        "api_key",
        "",
        "../hr_decisions",
    ):
        with pytest.raises(ConfigNotCacheableError):
            cache.get_object(kind, "global")
    for bad_key in ("../x", "a/b", "a b", "", "x" * 200, "a..b"):
        with pytest.raises(ConfigNotCacheableError):
            cache.get_object("settings", bad_key)


@pytest.mark.unit
def test_snapshot_bundle_and_object_immutable_serializable_stable_hash(tmp_path):
    db = tmp_path / "b.sqlite"
    store = ConfigStore(db)
    cache = RuntimeConfigCache(store, l1=L1Cache(), l2=NullCache())
    sync_config(root=CONFIG_SRC, store=store, cache=cache)
    bundle = cache.get_bundle()

    # 不可变：dict 嵌套赋值 / dataclass 字段赋值均抛错
    with pytest.raises(TypeError):
        bundle.snapshot.versions["settings:global"] = "9"
    with pytest.raises(TypeError):
        bundle.snapshot.items_hash["settings:global"] = "0"
    with pytest.raises(Exception):
        bundle.snapshot.bundle_hash = "f" * 64
    with pytest.raises(TypeError):
        bundle.versions["settings:global"] = "9"
    with pytest.raises(TypeError):
        bundle.items["settings:global"] = None
    with pytest.raises(TypeError):
        bundle.snapshot.versions["settings:global"] = "9"
    with pytest.raises(Exception):
        bundle.bundle_hash = "x"
    obj = bundle.get("settings:global")
    with pytest.raises(TypeError):
        obj.value["llm"]["mode"] = "real"
    with pytest.raises(Exception):
        obj.version = 99
    # 显式 thaw 后可改，不影响缓存
    copied = thaw(bundle.items["settings:global"].value)
    copied["llm"]["mode"] = "real"
    assert bundle.get("settings:global").value["llm"]["mode"] == "mock"
    assert isinstance(bundle.snapshot.versions, FrozenDict)

    # 可序列化回放
    snap = bundle.snapshot
    restored = ConfigSnapshot.model_validate_json(snap.model_dump_json())
    assert restored == snap
    snap2 = ConfigSnapshot.model_validate(snap.model_dump())
    assert snap2 == snap

    # 同版本集合 hash 稳定；任一依赖版本/sha 变化 hash 必变
    v = dict(snap.versions)
    i = dict(snap.items_hash)
    assert compute_snapshot_hash(v, i) == compute_snapshot_hash(dict(reversed(list(v.items()))), dict(i))
    assert compute_snapshot_hash(v, i) == compute_snapshot_hash(dict(v), dict(i))
    v2 = dict(v)
    v2["settings:global"] = "2"
    assert compute_snapshot_hash(v2, i) != compute_snapshot_hash(v, i)
    i2 = dict(i)
    i2["settings:global"] = "f" * 64
    assert compute_bundle_hash(i2) != compute_bundle_hash(i)
    assert compute_snapshot_hash(v, i2) != compute_snapshot_hash(v, i)
    # 映射顺序不影响 hash
    assert compute_bundle_hash({"a": "1", "b": "2"}) == compute_bundle_hash({"b": "2", "a": "1"})


@pytest.mark.integration
def test_invalidation_clears_l1_and_old_snapshot_survives(tmp_path):
    cfg = _copy_config(tmp_path)
    db = tmp_path / "b.sqlite"
    store = ConfigStore(db)
    fake_l2 = _FakeL2()
    cache = RuntimeConfigCache(store, l1=L1Cache(), l2=fake_l2)
    sync_config(root=cfg, store=store, cache=cache)
    old_bundle = cache.get_bundle()
    cache.get_object("rubric", "match_11d")
    assert len(cache.l1) == 2
    assert "bundle:scene1" in fake_l2.data

    settings_path = cfg / "settings.yaml"
    _write(settings_path, _read(settings_path).replace("timeout_seconds: 60", "timeout_seconds: 62"))
    result = sync_config(root=cfg, store=store, cache=cache)
    assert set(result.invalidated_keys) == {
        "settings:global",
        "rubric:match_11d",
        "questions:default",
        "interview:default",
        "rubric:resume_taxonomy",
        "bundle:scene1",
    }
    assert len(cache.l1) == 0
    assert "bundle:scene1" not in fake_l2.data
    assert "settings:global" not in fake_l2.data
    # 运行中的旧快照继续可用
    assert old_bundle.versions["settings:global"] == "1"
    assert old_bundle.get("settings:global").value["llm"]["timeout_seconds"] == 60
    # 下一次读取得到新版本、无半新半旧
    new_bundle = cache.get_bundle()
    assert new_bundle.versions["settings:global"] == "2"
    assert new_bundle.versions["rubric:match_11d"] == "1"
    assert new_bundle.get("settings:global").value["llm"]["timeout_seconds"] == 62
    assert new_bundle.bundle_hash == result.bundle_hash
    # 以版本集合重建旧快照一致性：所有依赖来自同一次 sync
    assert set(new_bundle.versions) == {k for spec in BUNDLE_SPECS.values() for k in spec}


@pytest.mark.integration
def test_invalidation_failure_after_db_commit_then_retry_converges(tmp_path, monkeypatch):
    cfg = _copy_config(tmp_path)
    db = tmp_path / "b.sqlite"
    store = ConfigStore(db)
    cache = RuntimeConfigCache(store, l1=L1Cache(), l2=NullCache())
    sync_config(root=cfg, store=store, cache=cache)
    old_bundle = cache.get_bundle()
    settings_path = cfg / "settings.yaml"
    _write(settings_path, _read(settings_path).replace("timeout_seconds: 60", "timeout_seconds: 63"))

    original_delete = cache.l1.delete
    monkeypatch.setattr(cache.l1, "delete", lambda key: (_ for _ in ()).throw(RuntimeError("L1 delete boom")))
    with pytest.raises(ConfigInvalidationError) as ei:
        sync_config(root=cfg, store=store, cache=cache)
    assert "L1 delete boom" in str(ei.value)
    # 写库已提交：新版本已是 current
    assert _rows(db, "SELECT version, is_current FROM config_items WHERE kind='settings' AND logical_key='global' ORDER BY version") == [
        (1, 0),
        (2, 1),
    ]
    assert old_bundle.versions["settings:global"] == "1"
    # 旧缓存仍在 L1（未失效成功，不谎报已失效）
    assert cache.l1.get("bundle:scene1") is old_bundle

    monkeypatch.setattr(cache.l1, "delete", original_delete)
    retry = sync_config(root=cfg, store=store, cache=cache)
    assert retry.changed is False
    assert len(cache.l1) == 0
    assert len(_rows(db, "SELECT 1 FROM config_items")) == 6  # 重试不新增版本
    fresh = cache.get_bundle()
    assert fresh.versions["settings:global"] == "2"
    assert fresh.bundle_hash == retry.bundle_hash


@pytest.mark.unit
def test_config_store_record_snapshot_append_only_and_scopes(tmp_path):
    db = tmp_path / "b.sqlite"
    store = ConfigStore(db)
    snap = ConfigSnapshot(
        versions={"settings:global": "1"},
        bundle_hash="a" * 64,
        items_hash={"settings:global": "b" * 64},
    )
    sid = store.record_snapshot("match", "app-1", versions=dict(snap.versions), bundle_hash=snap.bundle_hash)
    row = store.get_snapshot(sid)
    assert row is not None
    assert row["scope"] == "match" and row["ref_id"] == "app-1"
    with pytest.raises(ConfigStoreError):
        store.record_snapshot("bad_scope", "x", versions={}, bundle_hash="c" * 64)
    with pytest.raises(ConfigStoreError):
        store.record_snapshot("match", "", versions={}, bundle_hash="c" * 64)
    # append-only：直接 UPDATE/DELETE 必须失败
    conn = sqlite3.connect(str(db))
    try:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("UPDATE config_snapshots SET ref_id='hacked' WHERE snapshot_id=?", (sid,))
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM config_snapshots WHERE snapshot_id=?", (sid,))
    finally:
        conn.close()
    assert store.get_snapshot(sid)["ref_id"] == "app-1"


@pytest.mark.unit
def test_prepare_items_hashes_and_no_db_written_on_invalid_config(tmp_path):
    items, bundle_hash = prepare_items(CONFIG_SRC)
    assert len(items) == 5
    assert len(bundle_hash) == 64
    assert all(len(it.sha256) == 64 for it in items)

    cfg = _copy_config(tmp_path)
    spath = cfg / "settings.yaml"
    _write(spath, _read(spath).replace("llm:\n", 'llm:\n  secret: "top-secret-1"\n', 1))
    db = tmp_path / "b.sqlite"
    with pytest.raises(ConfigError):
        sync_config(root=cfg, db_path=db)
    # 未创建/未写入任何配置数据
    if db.exists():
        assert _rows(db, "SELECT 1 FROM config_items") == []
        assert _rows(db, "SELECT 1 FROM config_snapshots") == []


# --------------------------------------------------------------------------- #
# CLI（真实子进程：P0-G2-1 / CFG-01..05 / CFG-10）
# --------------------------------------------------------------------------- #
@pytest.mark.integration
def test_cli_config_sync_lifecycle_subprocess(tmp_path):
    cfg = _copy_config(tmp_path)
    db = tmp_path / "data" / "biz.sqlite"
    r1 = _run_cli("--root", str(cfg), "--db", str(db))
    assert r1.returncode == 0, r1.stdout + r1.stderr
    assert "inserted" in r1.stdout and "v0->v1" in r1.stdout
    assert "changed=true" in r1.stdout
    assert "l2=disabled" in r1.stderr  # 无 REDIS_URL 显式日志
    rows = _rows(db, "SELECT kind, logical_key, version, is_current FROM config_items")
    assert len(rows) == 5 and all(r[2] == 1 and r[3] == 1 for r in rows)
    assert len(_rows(db, "SELECT 1 FROM config_snapshots")) == 1

    r2 = _run_cli("--root", str(cfg), "--db", str(db), "--json")
    assert r2.returncode == 0, r2.stderr
    payload = json.loads(r2.stdout)
    assert payload["ok"] is True and payload["changed"] is False
    assert payload["bundle_hash"] == payload["snapshot"]["bundle_hash"]
    assert payload["invalidated_keys"] == [
        "settings:global",
        "rubric:match_11d",
        "questions:default",
        "interview:default",
        "rubric:resume_taxonomy",
        "bundle:scene1",
    ]
    assert len(_rows(db, "SELECT 1 FROM config_items")) == 5
    assert len(_rows(db, "SELECT 1 FROM config_snapshots")) == 1

    old_hash = payload["bundle_hash"]
    spath = cfg / "settings.yaml"
    _write(spath, _read(spath).replace("timeout_seconds: 60", "timeout_seconds: 65"))
    r3 = _run_cli("--root", str(cfg), "--db", str(db), "--json")
    assert r3.returncode == 0, r3.stderr
    payload3 = json.loads(r3.stdout)
    assert payload3["changed"] is True and payload3["bundle_hash"] != old_hash
    cur = _rows(db, "SELECT kind, logical_key, version FROM config_items WHERE is_current=1 ORDER BY kind")
    assert cur == [
        ("interview", "default", 1),
        ("questions", "default", 1),
        ("rubric", "match_11d", 1),
        ("rubric", "resume_taxonomy", 1),
        ("settings", "global", 2),
    ]
    assert len(_rows(db, "SELECT 1 FROM config_items")) == 6
    assert len(_rows(db, "SELECT 1 FROM config_snapshots")) == 2


@pytest.mark.integration
def test_cli_invalid_yaml_exits_nonzero_and_does_not_write_or_switch(tmp_path):
    cfg = _copy_config(tmp_path)
    db = tmp_path / "biz.sqlite"
    assert _run_cli("--root", str(cfg), "--db", str(db)).returncode == 0
    before = _rows(db, "SELECT kind, logical_key, version, is_current, sha256 FROM config_items ORDER BY kind, version")
    before_snaps = _rows(db, "SELECT snapshot_id FROM config_snapshots")

    qpath = cfg / "questions.yaml"
    good_q = _read(qpath)
    bad_variants = [
        "min_questions: [unclosed\n",
        "# only comment\n",
        "null\n",
        'version: "0.1.0"\nversion: "0.1.1"\n',
    ]
    for bad in bad_variants:
        _write(qpath, bad)
        r = _run_cli("--root", str(cfg), "--db", str(db))
        assert r.returncode != 0, f"应非零退出: {bad!r}"
        stderr = r.stderr + r.stdout
        assert "CONFIG SYNC FAILED" in stderr
        assert "questions.yaml" in stderr or "重复 key" in stderr or "YAML" in stderr
        assert _rows(db, "SELECT kind, logical_key, version, is_current, sha256 FROM config_items ORDER BY kind, version") == before
        assert _rows(db, "SELECT snapshot_id FROM config_snapshots") == before_snaps

    _write(qpath, good_q)
    rpath = cfg / "rubrics" / "match_11d.yaml"
    good_r = _read(rpath)
    _write(rpath, good_r.replace("weight: 18", "weight: 17.999", 1))
    r = _run_cli("--root", str(cfg), "--db", str(db))
    assert r.returncode != 0
    assert "CONFIG SYNC FAILED" in (r.stderr + r.stdout)
    assert "权重" in (r.stderr + r.stdout) or "match_11d" in (r.stderr + r.stdout)
    assert _rows(db, "SELECT kind, logical_key, version, is_current, sha256 FROM config_items ORDER BY kind, version") == before
    assert _rows(db, "SELECT snapshot_id FROM config_snapshots") == before_snaps
    _write(rpath, good_r)
    # 恢复后可正常 sync（幂等）
    r_ok = _run_cli("--root", str(cfg), "--db", str(db))
    assert r_ok.returncode == 0, r_ok.stderr


@pytest.mark.integration
def test_cli_secret_injection_rejected_never_echoed(tmp_path):
    cfg = _copy_config(tmp_path)
    db = tmp_path / "biz.sqlite"
    assert _run_cli("--root", str(cfg), "--db", str(db)).returncode == 0
    before = _rows(db, "SELECT kind, logical_key, version, is_current FROM config_items ORDER BY kind")
    spath = cfg / "settings.yaml"
    good = _read(spath)
    secret = "sk-ULTRA-SECRET-XYZ-987"
    _write(spath, good.replace("llm:\n", f'llm:\n  API_KEY: "{secret}"\n', 1))
    r = _run_cli("--root", str(cfg), "--db", str(db))
    assert r.returncode != 0
    combined = r.stdout + r.stderr
    assert secret not in combined
    assert "密钥类字段" in combined
    assert "llm.API_KEY" in combined
    assert _rows(db, "SELECT kind, logical_key, version, is_current FROM config_items ORDER BY kind") == before
    # 库与快照表里也没有密钥原值
    all_text = str(_rows(db, "SELECT value_json FROM config_items")) + str(_rows(db, "SELECT versions_json FROM config_snapshots"))
    assert secret not in all_text


@pytest.mark.integration
def test_cli_app_module_entry_and_chinese_space_path(tmp_path):
    cfg = _copy_config(tmp_path, name="配置 目录")
    db = tmp_path / "数据 目录" / "业务.sqlite"
    r = _run_cli("--root", str(cfg), "--db", str(db), "--json", module=True)
    assert r.returncode == 0, r.stdout + r.stderr
    payload = json.loads(r.stdout)
    assert payload["ok"] is True and payload["changed"] is True
    assert payload["db_path"] == str(db)
    cur = _rows(db, "SELECT COUNT(*) FROM config_items WHERE is_current=1")
    assert cur[0][0] == 5
