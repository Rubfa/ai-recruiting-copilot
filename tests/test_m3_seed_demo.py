"""M3 切片 F：`seed_demo.py --data-dir` 隔离契约（子进程实测，不写仓库默认 data/）。

校验：
1. `--data-dir` 将业务 SQLite / Checkpoint / 本地对象目录三条路径全部重定向到隔离目录，
   即使进程环境里已有 `DATABASE_URL` / `CHECKPOINT_DB_PATH` / `LOCAL_OBJECT_DIR` 也被覆盖；
2. 不传 `--data-dir` 的默认行为保持不变（由 `_settings_with_data_dir` 单独验证只改路径字段）；
3. 无外部服务配置时对象存储与检索显式走本地回退，输出保留降级说明，不伪造外部成功。
"""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED_SCRIPT = REPO_ROOT / "scripts" / "seed_demo.py"

pytestmark = [pytest.mark.m3_contract, pytest.mark.integration]


def _load_seed_module():
    spec = importlib.util.spec_from_file_location("seed_demo_under_test", SEED_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_settings_with_data_dir_overrides_only_three_storage_paths(tmp_path: Path) -> None:
    """纯函数契约：只重定向三条路径，其余设置（含 LLM 模式/配置目录）保持不变。"""
    from dataclasses import replace

    from app.core.settings import load_settings

    seed_module = _load_seed_module()
    base = replace(
        load_settings(),
        llm_mode=load_settings().llm_mode,
        database_url="sqlite+aiosqlite:///data/recruit.sqlite",
        checkpoint_db_path="data/checkpoints.sqlite",
        local_object_dir="data/objects",
        config_dir=REPO_ROOT / "config",
    )
    isolated_dir = tmp_path / "isolated"
    isolated, resolved_root = seed_module._settings_with_data_dir(base, isolated_dir)

    assert resolved_root == isolated_dir.resolve()
    assert isolated.business_db_path == isolated_dir.resolve() / "recruit.sqlite"
    assert isolated.checkpoint_db_path == str(isolated_dir.resolve() / "checkpoints.sqlite")
    assert isolated.local_object_dir == str(isolated_dir.resolve() / "objects")
    # 非路径字段保持不变
    assert isolated.llm_mode == base.llm_mode
    assert isolated.config_dir == base.config_dir
    assert isolated.database_url.startswith("sqlite+aiosqlite:///")
    assert (isolated_dir / "objects").is_dir()


def test_seed_demo_data_dir_isolates_all_storage_and_keeps_default_compatible(tmp_path: Path) -> None:
    """CLI 隔离实测：三路径全部落到 `--data-dir`，环境变量里的旧路径不被读写。"""
    isolated_dir = tmp_path / "seed-isolated"
    sentinel_dir = tmp_path / "must-not-be-used"
    sentinel_dir.mkdir()

    env = os.environ.copy()
    # 用空值阻止 `.env` 回填外部服务配置：对象存储走本地回退、检索走本地种子适配器
    env.update(
        {
            "LLM_MODE": "mock",
            "DATABASE_URL": f"sqlite+aiosqlite:///{(sentinel_dir / 'sentinel.sqlite').as_posix()}",
            "CHECKPOINT_DB_PATH": str(sentinel_dir / "sentinel-checkpoints.sqlite"),
            "LOCAL_OBJECT_DIR": str(sentinel_dir / "sentinel-objects"),
            "MINIO_ENDPOINT": "",
            "MINIO_ACCESS_KEY": "",
            "MINIO_SECRET_KEY": "",
            "MILVUS_URI": "",
            "REDIS_URL": "",
        }
    )

    proc = subprocess.run(
        [sys.executable, str(SEED_SCRIPT), "--data-dir", str(isolated_dir), "--json"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert proc.returncode == 0, f"seed_demo 失败: {proc.stdout}\n{proc.stderr}"
    summary = json.loads(proc.stdout)
    assert summary["ok"] is True
    assert summary["data_dir"] == str(isolated_dir.resolve())
    storage = summary["storage"]
    assert Path(storage["business_db"]) == isolated_dir.resolve() / "recruit.sqlite"
    assert Path(storage["checkpoint_db_path"]) == isolated_dir.resolve() / "checkpoints.sqlite"
    assert Path(storage["local_object_dir"]) == isolated_dir.resolve() / "objects"

    data = summary["data"]
    assert Path(data["business_db"]) == isolated_dir.resolve() / "recruit.sqlite"
    assert data["jobs"] == ["jd-ai-agent"]
    assert len(data["documents"]) == 3
    assert all(doc["parse_status"] == "parsed" for doc in data["documents"])
    assert data["object_store"]["backend"] == "local"
    assert data["object_store"]["fallback"] is True

    # 知识检索显式本地降级，不伪造 Milvus 成功
    knowledge = summary["knowledge"]
    assert knowledge["backend"] == "local_seed"
    assert knowledge["fallback"] is True
    assert knowledge["degraded"] is True
    assert knowledge["indexed_count"] > 0
    assert "未配置 MILVUS_URI" in knowledge["fallback_reason"]

    # 隔离目录里确实写入了业务库、配置与解析产物
    db_path = isolated_dir / "recruit.sqlite"
    assert db_path.is_file()
    conn = sqlite3.connect(db_path)
    try:
        jobs = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        config_items = conn.execute("SELECT COUNT(*) FROM config_items").fetchone()[0]
    finally:
        conn.close()
    assert jobs == 1
    assert docs == 3
    assert config_items >= 4
    object_files = [p for p in (isolated_dir / "objects").rglob("*") if p.is_file()]
    assert object_files, "本地对象目录应写入解析后的 Markdown 产物"

    # 环境变量中的哨兵路径没有被创建或改写（--data-dir 优先）
    assert not (sentinel_dir / "sentinel.sqlite").exists()
    assert not (sentinel_dir / "sentinel-checkpoints.sqlite").exists()
    assert not (sentinel_dir / "sentinel-objects").exists()
