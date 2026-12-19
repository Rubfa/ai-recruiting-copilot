#!/usr/bin/env python
"""配置同步唯一写入口：YAML → 校验 → L3 config_items 事务提交 → 失效 L1/L2 与依赖 bundle。

用法：
    python scripts/config_sync.py [--root CONFIG_DIR] [--db BUSINESS_DB] [--json]

口径（P0-G2：
- 合法 YAML 写入 config_items 新版本并切换 is_current；相同内容重复 sync 幂等（不增版本，exit 0）；
- 非法 YAML / schema 极值 / 密钥注入在写库前失败：exit 1，不写库、不切 current；
- 写入顺序严格为「先写库提交，再失效 L1 与依赖 bundle」；失效失败 exit 1（写库已提交，重试收敛）；
- 输出/日志统一经 redaction 脱敏，不回显任何密钥原值。
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.config import ConfigError  # noqa: E402
from app.core.config_store import (  # noqa: E402
    ConfigInvalidationError,
    ConfigStore,
    ConfigStoreError,
    ConfigSyncError,
    sync_config,
)
from app.core.redaction import redact_text  # noqa: E402
from app.core.runtime_cache import (  # noqa: E402
    L1Cache,
    NullCache,
    RuntimeConfigCache,
    build_l2_cache,
)
from app.core.settings import load_settings  # noqa: E402

LOGGER = logging.getLogger("config_sync")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="config_sync.py",
        description="配置同步唯一写入口：校验 config/*.yaml 并写入 config_items（先写库、后失效缓存）",
    )
    parser.add_argument("--root", default=None, help="配置目录（默认 CONFIG_DIR 或仓库 config/）")
    parser.add_argument("--db", default=None, help="业务 SQLite 路径（默认设置 DATABASE_URL 对应路径）")
    parser.add_argument(
        "--with-personas",
        action="store_true",
        help="同时同步场景二人设资产（core:interview_core + persona:<id>）并失效 persona bundle",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    return parser


def _print_human(result, l1: L1Cache, l2) -> None:  # noqa: ANN001
    out = sys.stdout
    out.write("=== config-sync：配置同步（先写库 → 后失效 L1/bundle）===\n")
    out.write(f"db={result.db_path}\n")
    out.write(
        f"changed={str(result.changed).lower()} bundle_hash={result.bundle_hash} "
        f"items={len(result.items)} invalidated={len(result.invalidated_keys)}\n"
    )
    for st in result.items:
        short = st.sha256[:12]
        if st.action == "unchanged":
            out.write(f"  {st.key:<26} unchanged v{st.version} sha={short}…\n")
        else:
            out.write(
                f"  {st.key:<26} {st.action} v{st.previous_version or 0}->v{st.version} sha={short}…\n"
            )
    out.write(f"invalidated_keys={','.join(result.invalidated_keys)}\n")
    out.write(f"audit_snapshot_id={result.audit_snapshot_id or '（无变更，无新审计行）'}\n")
    out.write(f"l1_entries={len(l1)} l2_backend={getattr(l2, 'backend', 'unknown')} l2_status={getattr(l2, 'status', 'unknown')}\n")
    out.write(f"snapshot={json.dumps(result.snapshot.model_dump(), ensure_ascii=False, sort_keys=True)}\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    try:
        settings = load_settings()
        root = Path(args.root) if args.root else Path(settings.config_dir)
        db_path = Path(args.db) if args.db else Path(settings.business_db_path)

        store = ConfigStore(db_path)
        l1 = L1Cache(max_items=2048)
        l2 = build_l2_cache(settings.redis_url if isinstance(settings.redis_url, str) else None)
        cache = RuntimeConfigCache(store, l1=l1, l2=l2)

        result = sync_config(
            root=root,
            store=store,
            cache=cache,
            include_interview_assets=bool(args.with_personas),
        )
    except (ConfigError, ConfigSyncError, ConfigStoreError, ConfigInvalidationError, OSError, Exception) as exc:  # noqa: BLE001
        # 统一脱敏：任何异常都不得回显密钥原值；不打印 traceback 原值
        message = redact_text(f"{type(exc).__name__}: {exc}")
        if args.json:
            print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
        else:
            print(f"CONFIG SYNC FAILED: {message}", file=sys.stderr)
        return 1

    if args.json:
        payload = {"ok": True, **result.to_dict()}
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(result, l1, l2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
