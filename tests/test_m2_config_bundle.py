"""M2 切片 B：场景二 persona bundle 纳入 5 个面试 Prompt（版本+真实 sha256）与失效联动。"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from app.core.config_store import ConfigStore, sync_config
from app.core.personas import INTERVIEW_PROMPT_NAMES, PERSONA_IDS, PersonaError
from app.core.prompts import PromptError, PromptLoader
from app.core.runtime_cache import (
    L1Cache,
    RuntimeConfigCache,
    SOURCE_L1,
    SOURCE_REDIS,
    SOURCE_SQLITE,
    compute_bundle_hash,
    prompt_bundle_objects,
)

pytestmark = [pytest.mark.m2_contract, pytest.mark.unit]

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_SRC = REPO_ROOT / "config"
PROMPTS_SRC = REPO_ROOT / "prompts"


class _JsonL2:
    """最小 L2：JSON 往返，模拟 Redis 序列化。"""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get(self, key: str) -> Any | None:
        raw = self.data.get(key)
        return json.loads(raw) if raw is not None else None

    def set(self, key: str, value: Any, ttl_seconds: float | None = None) -> None:
        self.data[key] = json.dumps(value, ensure_ascii=False)

    def delete(self, key: str) -> bool:
        return self.data.pop(key, None) is not None


def _copy_tree(src: Path, dst: Path) -> Path:
    shutil.copytree(src, dst)
    return dst


def _bundle_keys(pid: str) -> set[str]:
    return {"core:interview", f"persona:{pid}", "settings:global"} | {
        f"prompt:{name}" for name in INTERVIEW_PROMPT_NAMES
    }


def test_persona_bundle_includes_five_prompts_with_real_hash_and_not_in_config_items(tmp_path: Path) -> None:
    db = tmp_path / "biz.sqlite"
    store = ConfigStore(db)
    loader = PromptLoader(root=PROMPTS_SRC)
    cache = RuntimeConfigCache(store, l2=_JsonL2(), prompt_loader=loader)
    result = sync_config(root=CONFIG_SRC, store=store, cache=cache, include_interview_assets=True)
    # Prompt 不写入 config_items：5 个 M0 配置项（含 resume_taxonomy）+ 1 个 core + 3 个 persona
    keys = {it.key for it in result.items}
    assert "core:interview" in keys
    assert {f"persona:{pid}" for pid in PERSONA_IDS} <= keys
    assert all(not k.startswith("prompt:") for k in keys)
    assert all(not k.startswith("prompt:") for k in (r.key for r in store.list_current()))

    pid = PERSONA_IDS[0]
    bundle = cache.get_bundle(f"persona:{pid}")
    assert set(bundle.items) == _bundle_keys(pid)
    prompts = prompt_bundle_objects(loader)
    assert set(prompts) == {f"prompt:{name}" for name in INTERVIEW_PROMPT_NAMES}
    for name in INTERVIEW_PROMPT_NAMES:
        item = bundle.items[f"prompt:{name}"]
        tpl = loader.load(name)
        assert isinstance(item.version, str) and item.version == tpl.version
        assert item.sha256 == tpl.sha256
        assert len(item.sha256) == 64
    # bundle_hash 覆盖全部 8 个子项（core:interview + persona:<id> + settings:global + 5 个面试 Prompt；含 Prompt 的版本+sha256）
    assert bundle.bundle_hash == compute_bundle_hash({k: v.sha256 for k, v in bundle.items.items()})
    # 任一 Prompt 子项哈希变化都会改变整体 bundle hash
    mutated = {k: (v.sha256 if k != "prompt:interview_report" else "0" * 64) for k, v in bundle.items.items()}
    assert compute_bundle_hash(mutated) != bundle.bundle_hash


def test_prompt_change_invalidates_cached_persona_bundle_l1_and_l2(tmp_path: Path) -> None:
    db = tmp_path / "biz.sqlite"
    store = ConfigStore(db)
    cfg_root = _copy_tree(CONFIG_SRC, tmp_path / "config")
    prompts_root = _copy_tree(PROMPTS_SRC, tmp_path / "prompts")
    l1 = L1Cache()
    l2 = _JsonL2()
    cache1 = RuntimeConfigCache(store, l1=l1, l2=l2, prompt_loader=PromptLoader(root=prompts_root))
    sync_config(root=cfg_root, store=store, cache=cache1, include_interview_assets=True)
    pid = PERSONA_IDS[0]
    bundle_key = f"bundle:persona:{pid}"
    before = cache1.get_bundle(f"persona:{pid}")
    assert cache1.last_source == SOURCE_SQLITE
    assert l1.get(bundle_key) is not None and bundle_key in l2.data

    # 修改 Prompt 文件（不改 config_items，不改 DB 版本）
    prompt_file = prompts_root / "interview_compose_reply.jinja2"
    prompt_file.write_text(prompt_file.read_text(encoding="utf-8") + "\n请保持简短直接。\n", encoding="utf-8")
    loader2 = PromptLoader(root=prompts_root)
    cache2 = RuntimeConfigCache(store, l1=l1, l2=l2, prompt_loader=loader2)
    after = cache2.get_bundle(f"persona:{pid}")
    assert after.bundle_hash != before.bundle_hash
    assert cache2.last_source == SOURCE_SQLITE
    new_sha = loader2.load("interview_compose_reply").sha256
    assert after.items["prompt:interview_compose_reply"].sha256 == new_sha
    assert after.items["prompt:interview_compose_reply"].sha256 != before.items["prompt:interview_compose_reply"].sha256

    # L2 中旧 bundle 同样视为过期并回源重建
    l1_clear = L1Cache()
    l2_old = _JsonL2()
    l2_old.data[bundle_key] = _bundle_payload(before)
    cache3 = RuntimeConfigCache(store, l1=l1_clear, l2=l2_old, prompt_loader=loader2)
    rebuilt = cache3.get_bundle(f"persona:{pid}")
    assert cache3.last_source == SOURCE_SQLITE
    assert rebuilt.bundle_hash == after.bundle_hash
    # 重建后写入 L2，后续可命中 L2 且内容一致
    l1_clear.clear()
    hit_l2 = cache3.get_bundle(f"persona:{pid}")
    assert cache3.last_source == SOURCE_REDIS
    assert hit_l2.bundle_hash == after.bundle_hash
    # 未受影响的场景一 bundle 仍正常命中 L1
    scene = cache1.get_bundle("scene1")
    assert cache1.get_bundle("scene1") is scene
    assert cache1.last_source == SOURCE_L1


def _bundle_payload(bundle: Any) -> str:
    """借助 runtime_cache 内部序列化器构造一份旧 L2 bundle 载荷。"""
    from app.core.runtime_cache import _bundle_to_cache_payload

    return json.dumps(_bundle_to_cache_payload(bundle), ensure_ascii=False)


def test_missing_prompt_fails_closed_without_caching_partial_bundle(tmp_path: Path) -> None:
    db = tmp_path / "biz.sqlite"
    store = ConfigStore(db)
    cfg_root = _copy_tree(CONFIG_SRC, tmp_path / "config")
    prompts_root = _copy_tree(PROMPTS_SRC, tmp_path / "prompts")
    loader = PromptLoader(root=prompts_root)
    cache = RuntimeConfigCache(store, l2=_JsonL2(), prompt_loader=loader)
    sync_config(root=cfg_root, store=store, cache=cache, include_interview_assets=True)
    (prompts_root / "interview_report.jinja2").unlink()
    broken_loader = PromptLoader(root=prompts_root)
    l1 = L1Cache()
    l2 = _JsonL2()
    cache2 = RuntimeConfigCache(store, l1=l1, l2=l2, prompt_loader=broken_loader)
    pid = PERSONA_IDS[0]
    with pytest.raises(PromptError) as ei:
        cache2.get_bundle(f"persona:{pid}")
    assert ei.value.code == "PROMPT_NOT_FOUND"
    assert l1.get(f"bundle:persona:{pid}") is None
    assert f"bundle:persona:{pid}" not in l2.data


def test_invalid_persona_asset_does_not_switch_current(tmp_path: Path) -> None:
    db = tmp_path / "biz.sqlite"
    store = ConfigStore(db)
    cfg_root = _copy_tree(CONFIG_SRC, tmp_path / "config")
    first = sync_config(root=cfg_root, store=store, include_interview_assets=True)
    assert first.changed is True
    pid = PERSONA_IDS[0]
    row_before = store.get_current("persona", pid)
    assert row_before is not None
    # 篡改角色包正文（与 manifest 声明哈希不一致），sync 必须 fail-closed 且不切 current
    persona_md = cfg_root / "personas" / pid / "persona.md"
    persona_md.write_text(persona_md.read_text(encoding="utf-8") + "\n篡改行。\n", encoding="utf-8")
    with pytest.raises(PersonaError) as ei:
        sync_config(root=cfg_root, store=store, include_interview_assets=True)
    assert ei.value.code == "PERSONA_TAMPERED"
    row_after = store.get_current("persona", pid)
    assert row_after is not None
    assert row_after.version == row_before.version
    assert row_after.sha256 == row_before.sha256
