"""跨进程 kill→resume 测试辅助进程（不要被 pytest 收集为测试）。"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from app.core.settings import REPO_ROOT, Settings
from app.domain.enums import LLMMode
from app.engine import ScreeningEngine
from app.providers.llm import MockProvider
from app.skills import build_registry


async def _main() -> None:
    args = json.loads(sys.argv[1])
    tmp = Path(args["tmp"])
    settings = Settings(
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{tmp / 'recruit.sqlite'}",
        checkpoint_db_path=str(tmp / "checkpoints.sqlite"),
        sqlite_busy_timeout_ms=5000,
        local_object_dir=str(tmp / "objects"),
        redis_url=None,
        config_dir=REPO_ROOT / "config",
    )
    provider = MockProvider()
    out: dict = {"error": False}
    engine = ScreeningEngine(settings, provider=provider, registry=build_registry())
    await engine.open()
    try:
        if args["action"] == "start":
            r = await engine.start(args["app"], args["job"], resume_text=args["resume"], resume_doc_id="resume:cross")
        else:
            r = await engine.resume(args["app"], args["payload"])
        out.update(
            interrupted=r.interrupted,
            status=r.status,
            interrupt_gate=(r.interrupt_payload or {}).get("gate") if r.interrupted else None,
        )
        out["counts"] = await engine.store.table_counts()
        out["calls"] = dict(provider.calls_by_purpose)
        if r.state.get("question_set"):
            out["qs_status"] = r.state["question_set"].get("status")
        sent1 = await engine.dispatch_notifications()
        sent2 = await engine.dispatch_notifications()
        out["sent1"] = sent1
        out["sent2"] = sent2
    except Exception as exc:  # noqa: BLE001 - 期望错误路径
        if not args.get("expect_error"):
            raise
        out.update(error=True, error_type=type(exc).__name__, error_msg=str(exc)[:200],
                   calls=dict(provider.calls_by_purpose))
        try:
            out["counts"] = await engine.store.table_counts()
        except Exception:  # noqa: BLE001
            pass
    finally:
        if not args.get("hard_exit"):
            await engine.close()
    print("RESULT:" + json.dumps(out, ensure_ascii=False), flush=True)
    if args.get("hard_exit"):
        # 模拟 kill：进程立即退出，不做优雅关闭/不 checkpoint WAL
        os._exit(0)


if __name__ == "__main__":
    asyncio.run(_main())
