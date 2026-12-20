"""演示数据种子脚本（`make seed` / `python scripts/seed_demo.py`）。

做什么：
1. 把 `config/*.yaml` 作为 seed 写入 config_items（复用 config-sync 唯一写入口）；
2. 写入金标 JD（jd-ai-agent）与 3 份示例简历解析文档（sha256 幂等，对象存储落 parsed/*.md）；
3. 构建知识检索（Milvus 可用则建集合 + 种子题库入索引；不可用则显式回退本地种子适配器并打印原因）。

不做什么：不联网下载、不写密钥、不伪造 Milvus 成功（回退/降级在输出中显式标注）。
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.db import BusinessStore  # noqa: E402
from app.core.object_store import build_object_store, persist_parsed_document  # noqa: E402
from app.core.redaction import redact_text  # noqa: E402
from app.core.settings import load_settings  # noqa: E402
from app.domain.enums import DocumentKind  # noqa: E402
from app.domain.models import JobSpec  # noqa: E402
from app.services.ingest import parse_file  # noqa: E402
from app.services.knowledge import build_knowledge_retriever  # noqa: E402

logger = logging.getLogger("seed_demo")

GOLDEN_ROOT = REPO_ROOT / "tests" / "fixtures" / "golden" / "jd-ai-agent"
DEFAULT_JD = GOLDEN_ROOT / "jd.json"
DEFAULT_RESUMES = (
    GOLDEN_ROOT / "resumes" / "res-jd-ai-agent-01.md",
    GOLDEN_ROOT / "resumes" / "res-jd-ai-agent-05.md",
    GOLDEN_ROOT / "resumes" / "res-jd-ai-agent-09.md",
)


async def _seed_jobs_and_resumes(settings: Any, *, jd_path: Path, resumes: Sequence[Path]) -> dict[str, Any]:
    business_db = settings.business_db_path
    obj_store, info = build_object_store(
        settings.local_object_dir,
        minio_endpoint=settings.minio_endpoint,
        minio_access_key=settings.minio_access_key,
        minio_secret_key=settings.minio_secret_key,
        minio_bucket=settings.minio_bucket,
        minio_secure=settings.minio_secure,
    )
    job_saved: list[str] = []
    docs_saved: list[dict[str, Any]] = []
    job = json.loads(jd_path.read_text(encoding="utf-8"))
    if not isinstance(job, dict):
        raise ValueError(f"JD 文件顶层必须是对象: {jd_path}")
    job["job_id"] = str(job.get("job_id") or "jd-ai-agent")
    JobSpec.model_validate(job)

    store = await BusinessStore.open(business_db, busy_timeout_ms=settings.sqlite_busy_timeout_ms)
    try:
        await store.upsert_job(job, status="active")
        job_saved.append(job["job_id"])
        for resume_path in resumes:
            raw = resume_path.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            existing = await store.find_document_by_sha256(sha, kind="resume")
            if existing is not None:
                docs_saved.append({"doc_id": existing["doc_id"], "idempotent": True})
                continue
            doc_id = f"resume-{sha[:16]}"
            parsed = parse_file(resume_path, doc_id, DocumentKind.RESUME)
            persisted = persist_parsed_document(obj_store, parsed, raw_bytes=raw)
            saved = await store.save_document(
                {
                    "doc_id": doc_id,
                    "kind": "resume",
                    "source_channel": "seed",
                    "filename": resume_path.name,
                    "sha256": sha,
                    "minio_key": persisted.markdown_key,
                    "parser": parsed.parser,
                    "parse_status": parsed.status.value,
                    "page_count": len(parsed.pages),
                    "injection_hits": list(parsed.injection_hits),
                    "markdown_ref": persisted.markdown_key,
                    "job_id": job["job_id"],
                }
            )
            docs_saved.append(
                {"doc_id": saved["doc_id"], "parse_status": saved["parse_status"], "idempotent": False}
            )
    finally:
        await store.close()
    return {
        "business_db": str(business_db),
        "jobs": job_saved,
        "documents": docs_saved,
        "object_store": {"backend": info.backend, "fallback": info.fallback, "fallback_reason": info.fallback_reason},
    }


def _settings_with_data_dir(settings: Any, data_dir: Path | str) -> tuple[Any, Path]:
    """为 `--data-dir` 派生隔离的三条存储路径（SQLite / Checkpoint / 本地对象存储）。

    只覆盖路径字段，不改 LLM / 检索等其它配置；默认不传 `--data-dir` 时
    `run_seed` 不调用本函数，保持既有行为完全不变。
    """
    root = Path(data_dir).expanduser().resolve()
    object_dir = root / "objects"
    root.mkdir(parents=True, exist_ok=True)
    object_dir.mkdir(parents=True, exist_ok=True)
    db_path = root / "recruit.sqlite"
    checkpoint_path = root / "checkpoints.sqlite"
    isolated = replace(
        settings,
        database_url=f"sqlite+aiosqlite:///{db_path.as_posix()}",
        checkpoint_db_path=str(checkpoint_path),
        local_object_dir=str(object_dir),
    )
    return isolated, root


def run_seed(
    *,
    jd_path: Path = DEFAULT_JD,
    resumes: Sequence[Path] = DEFAULT_RESUMES,
    sync_config_flag: bool = True,
    seed_path: Path | None = None,
    data_dir: Path | str | None = None,
) -> dict[str, Any]:
    """执行种子写入并返回可打印/可 JSON 化的摘要。

    `data_dir` 为新增的可选隔离目录（additive）：传入时仅将业务 SQLite、
    Checkpoint 与本地对象目录重定向到该目录，不读取/改写仓库默认 `data/`。
    """
    from app.core.config_store import sync_config

    settings = load_settings()
    summary: dict[str, Any] = {"ok": True}
    if data_dir is not None:
        settings, resolved_data_dir = _settings_with_data_dir(settings, data_dir)
        summary["data_dir"] = str(resolved_data_dir)
        summary["storage"] = {
            "business_db": str(settings.business_db_path),
            "checkpoint_db_path": settings.checkpoint_db_path,
            "local_object_dir": settings.local_object_dir,
        }
    if sync_config_flag:
        from app.core.runtime_cache import build_runtime_config_cache

        config_cache = build_runtime_config_cache(
            settings, business_db_path=settings.business_db_path
        )
        sync_res = sync_config(
            root=settings.config_dir,
            db_path=settings.business_db_path,
            cache=config_cache,
        )
        summary["config_sync"] = {
            "changed": sync_res.changed,
            "items": len(sync_res.items),
            "bundle_hash": sync_res.bundle_hash,
        }
    summary["data"] = asyncio.run(_seed_jobs_and_resumes(settings, jd_path=jd_path, resumes=resumes))

    retriever, vec_info = build_knowledge_retriever(settings, seed_path=seed_path)
    _ = retriever  # 构建即完成建集合/种子入索引；运行期由出题节点按需调用
    summary["knowledge"] = {
        "backend": vec_info.backend,
        "fallback": vec_info.fallback,
        "degraded": vec_info.degraded,
        "fallback_reason": vec_info.fallback_reason,
        "collection": vec_info.collection,
        "indexed_count": vec_info.indexed_count,
        "mianshiya_enabled": vec_info.mianshiya_enabled,
    }
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="seed_demo", description="写入演示数据与种子题库索引")
    parser.add_argument("--jd", default=str(DEFAULT_JD), help="金标 JD JSON 路径")
    parser.add_argument("--resume", action="append", default=None, help="示例简历路径（可重复；省略用金标 3 份）")
    parser.add_argument("--seed", default=None, help="种子题库 YAML 路径（默认 config/seed_questions.yaml）")
    parser.add_argument(
        "--data-dir",
        default=None,
        help="隔离数据目录：派生 SQLite / Checkpoint / 本地对象目录（不写仓库默认 data/）",
    )
    parser.add_argument("--no-config-sync", action="store_true", help="跳过 config_items 种子同步")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON 摘要")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        resumes = [Path(p) for p in args.resume] if args.resume else list(DEFAULT_RESUMES)
        summary = run_seed(
            jd_path=Path(args.jd),
            resumes=resumes,
            sync_config_flag=not args.no_config_sync,
            seed_path=Path(args.seed) if args.seed else None,
            data_dir=Path(args.data_dir) if args.data_dir else None,
        )
    except Exception as exc:  # noqa: BLE001 - 种子脚本失败须显式非零退出且不回显密钥
        message = redact_text(f"{type(exc).__name__}: {exc}")
        if args.json:
            print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
        else:
            print(f"SEED FAILED: {message}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print("=== seed_demo 完成 ===")
        if "data_dir" in summary:
            print(f"data_dir={summary['data_dir']}")
        if "config_sync" in summary:
            print(f"config_sync: changed={summary['config_sync']['changed']} items={summary['config_sync']['items']}")
        data = summary["data"]
        print(f"business_db={data['business_db']}")
        print(f"jobs={', '.join(data['jobs'])}")
        for d in data["documents"]:
            print(f"document={d['doc_id']} parse_status={d.get('parse_status', '')} idempotent={d.get('idempotent')}")
        kb = summary["knowledge"]
        print(
            f"knowledge: backend={kb['backend']} fallback={kb['fallback']} degraded={kb['degraded']} "
            f"indexed={kb['indexed_count']} collection={kb['collection']} mianshiya={kb['mianshiya_enabled']}"
        )
        if kb["fallback_reason"]:
            print(f"knowledge_fallback_reason={kb['fallback_reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
