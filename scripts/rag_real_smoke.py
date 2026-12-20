"""task-16 真实 RAG 冒烟：本机 BGE-M3（稠密 1024 + 稀疏）+ BGE-Reranker-Large + 真实 Milvus 取证脚本。

用法（PowerShell/CMD 均可，模型目录不写死，通过参数或环境变量传入）::

    .venv\\Scripts\\python.exe scripts\\rag_real_smoke.py \\
        --m3-path <BGE-M3 本地目录> \\
        --reranker-path <BGE-Reranker-Large 本地目录> \\
        --milvus-uri http://localhost:19530 \\
        --collection recruit_knowledge_v1 \\
        --json-out docs/assets/m3/task13-rag-real-smoke.json

口径：
- 只从本机目录加载真实模型（不联网下载、不读取 .env、不打印任何密钥）；
- 真实 Milvus 集合若维度不是 1024 会被本应用重建（只 drop 本集合，不动其他集合）；
- 输出 JSON 记录：模型目录/权重文件名与字节数（含 sparse_linear.pt / colbert_linear.pt 存在性与字节数）、
  加载耗时、查询编码/检索/重排耗时、查询稠密向量真实维度=1024、稀疏 token 数/权重和/摘要、
  种子入库数、hits 的 chunk_id/score/rerank_score/sparse_score、backend 标记、
  集合重建前后维度、显式降级负例（未配置 BGE / 模型路径不存在 / CUDA 不可用 /
  缺 sparse_linear.pt / 缺 colbert_linear.pt / 运行期文档编码失败 / 运行期查询编码失败），
  以及两次独立子进程稀疏探测的跨进程一致性（`--probe-sparse-only` 子进程模式）；
- 任一检查项失败时进程返回非 0，不空口宣称通过。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import torch  # noqa: E402

from app.core.redaction import redact_text  # noqa: E402
from app.services import knowledge  # noqa: E402
from app.services.knowledge import (  # noqa: E402
    RetrievalResult,
    build_knowledge_retriever,
    load_seed_questions,
    seed_records_to_chunks,
)
from app.services.rag_models import (  # noqa: E402
    BGE_M3_BACKEND,
    BGE_M3_DIM,
    BGE_RERANKER_BACKEND,
    HASH_BACKEND,
    BGE_M3Embedder,
    clear_bge_provider_cache,
    describe_model_files,
    load_bge_providers,
)

SMOKE_QUERY = "LangGraph 多步 Agent 工作流如何编排与恢复？"
NO_BGE_REASON_KEY = "未配置 BGE_M3_MODEL_PATH"
MISSING_REASON_KEY = "BGE 模型加载失败"


def _sparse_fact(sparse: Any) -> dict[str, Any]:
    """把稀疏权重字典压缩成可跨进程比对的事实：token 数、权重和（6 位小数）、规范摘要。"""
    items: list[tuple[str, float]] = []
    if isinstance(sparse, dict):
        for key, value in sparse.items():
            try:
                weight = round(float(value), 6)
            except (TypeError, ValueError):
                continue
            if weight > 0.0:
                items.append((str(key), weight))
    items.sort(key=lambda item: item[0])
    canonical = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return {
        "sparse_tokens": len(items),
        "sparse_weight_sum": round(sum(weight for _, weight in items), 6),
        "sparse_digest": digest,
    }


def _fake_dense_1024(text: str) -> list[float]:
    """测试替身用的确定性 1024 维归一化向量（仅供运行期降级负例，不冒充真实 BGE）。"""
    import math

    raw = [float((hashlib.sha256(f"{text}:{i}".encode("utf-8")).digest()[0]) + 1) for i in range(1024)]
    norm = math.sqrt(sum(v * v for v in raw)) or 1.0
    return [v / norm for v in raw]


class _DocFailEmbedder:
    """运行期文档编码失败替身：构造可用，embed_documents 必抛异常。"""

    backend = BGE_M3_BACKEND
    dim = BGE_M3_DIM

    def embed_documents(self, texts):
        raise RuntimeError("task16 smoke doc encode exploded")

    def embed_query(self, text):
        raise RuntimeError("task16 smoke query encode exploded")


class _QueryFailEmbedder:
    """运行期查询编码失败替身：文档编码成功（确定性伪向量），embed_query 必抛异常。"""

    backend = BGE_M3_BACKEND
    dim = BGE_M3_DIM

    def embed_documents(self, texts):
        return ([_fake_dense_1024(str(t)) for t in texts], [{"1": 1.0} for _ in texts])

    def embed_query(self, text):
        raise RuntimeError("task16 smoke query encode exploded")


class _StubReranker:
    """运行期负例替身：重排调用即失败（用于验证文档/查询编码失败时不会误报重排降级）。"""

    backend = BGE_RERANKER_BACKEND

    def score(self, query, texts):
        raise RuntimeError("task16 smoke reranker should not be called")


# --------------------------------------------------------------------------- #
# 计时包装：真实调用透传到 BGE 实现，只统计耗时、调用次数与稀疏事实（不改变生产代码行为）
# --------------------------------------------------------------------------- #
class _TimedEmbedder:
    """包装真实 BGE_M3Embedder，统计文档/查询编码耗时、调用与稀疏 token/权重事实。"""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.backend = inner.backend
        self.dim = inner.dim
        self.doc_calls = 0
        self.doc_texts = 0
        self.doc_ms = 0.0
        self.query_calls = 0
        self.query_ms = 0.0
        self.doc_facts: dict[str, dict[str, Any]] = {}
        self.doc_dense_dims: dict[str, int] = {}
        self.last_query_dense_dim = 0
        self.last_query_sparse_fact: dict[str, Any] = {}
        self.query_dense_dims: list[int] = []

    def embed_documents(self, texts):
        items = list(texts)
        start = time.perf_counter()
        out = self.inner.embed_documents(items)
        self.doc_ms += (time.perf_counter() - start) * 1000.0
        self.doc_calls += 1
        self.doc_texts += len(items)
        if isinstance(out, tuple) and len(out) == 2:
            dense_vecs, sparse_weights = out
            for text, dense, sparse in zip(items, dense_vecs, sparse_weights):
                key = str(text)
                self.doc_dense_dims[key] = len(dense)
                self.doc_facts[key] = _sparse_fact(sparse)
        return out

    def embed_query(self, text):
        start = time.perf_counter()
        out = self.inner.embed_query(text)
        self.query_ms += (time.perf_counter() - start) * 1000.0
        self.query_calls += 1
        if isinstance(out, tuple) and len(out) == 2:
            dense, sparse = out
            self.last_query_dense_dim = len(dense)
            self.query_dense_dims.append(len(dense))
            self.last_query_sparse_fact = _sparse_fact(sparse)
        return out


class _TimedReranker:
    """包装真实 BGE_Reranker，统计重排耗时、调用次数与打分对数。"""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.backend = inner.backend
        self.calls = 0
        self.pairs = 0
        self.ms = 0.0

    def score(self, query, texts):
        start = time.perf_counter()
        out = self.inner.score(query, texts)
        self.ms += (time.perf_counter() - start) * 1000.0
        self.calls += 1
        self.pairs += len(list(texts))
        return out


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000.0, 2)


def _settings(
    *,
    milvus_uri: str | None,
    collection: str,
    m3_path: str | None,
    reranker_path: str | None,
    device: str,
) -> SimpleNamespace:
    """构造与 Settings 同形的只读配置（不读取 .env，避免混入本机密钥）。"""
    return SimpleNamespace(
        milvus_uri=milvus_uri,
        milvus_collection=collection,
        mianshiya_enabled=False,
        config_dir=None,
        bge_m3_model_path=m3_path,
        bge_reranker_path=reranker_path,
        embedding_device=device,
    )


def _result_facts(result: RetrievalResult, *, store_dim: int | None = None) -> dict[str, Any]:
    """把检索结果压缩成可复核事实（不包含完整长文本）。"""
    hits = []
    for hit in result.hits:
        hits.append(
            {
                "chunk_id": hit.get("chunk_id"),
                "doc_id": hit.get("doc_id"),
                "text_preview": str(hit.get("text", ""))[:80],
                "score": hit.get("score"),
                "rerank_score": hit.get("rerank_score"),
                "rerank_mode": hit.get("rerank_mode"),
                "dense_score": hit.get("dense_score"),
                "sparse_score": hit.get("sparse_score"),
            }
        )
    return {
        "backend": result.backend,
        "degraded": result.degraded,
        "degraded_reason": result.degraded_reason,
        "embedding_backend": result.embedding_backend,
        "reranker_backend": result.reranker_backend,
        "cliff": result.cliff,
        "hits_count": len(result.hits),
        "hits": hits,
        "store_dim": store_dim,
    }


def _negative_case(name: str, *, milvus_uri: str | None, collection: str, m3_path, rr_path, device: str) -> dict:
    """运行一个显式降级负例并返回事实（不加载真实模型、不碰 Milvus）。"""
    start = time.perf_counter()
    retriever, info = build_knowledge_retriever(
        _settings(
            milvus_uri=milvus_uri,
            collection=collection,
            m3_path=m3_path,
            reranker_path=rr_path,
            device=device,
        )
    )
    result = retriever.search(SMOKE_QUERY, top_k=3)
    local_dim = len(next(iter(retriever.local._dense.values())))  # noqa: SLF001 - 取证读取降级向量维度
    return {
        "case": name,
        "elapsed_ms": _ms(start),
        "info": info.to_dict(),
        "local_dim": local_dim,
        "result": _result_facts(result, store_dim=local_dim),
    }


def _describe_collection(uri: str, collection: str) -> dict[str, Any]:
    """只读查询真实 Milvus 集合状态：是否存在、dense_vector 维度、行数（失败返回 error 文本）。"""
    try:
        with httpx.Client(base_url=uri.rstrip("/"), timeout=5.0) as client:
            listed = client.post("/v2/vectordb/collections/list", json={}).json()
            names = listed.get("data") or []
            if collection not in names:
                return {"exists": False, "dim": None, "row_count": None}
            described = client.post(
                "/v2/vectordb/collections/describe", json={"collectionName": collection}
            ).json()
            fields = (described.get("data") or {}).get("fields") or []
            dim = None
            for field in fields:
                if field.get("name") == "dense_vector":
                    for param in field.get("params") or []:
                        if param.get("key") == "dim":
                            dim = int(param.get("value"))
            counted = client.post(
                "/v2/vectordb/entities/query",
                json={
                    "collectionName": collection,
                    "filter": 'chunk_id != ""',
                    "outputFields": ["count(*)"],
                },
            ).json()
            row_count = None
            data = counted.get("data")
            if isinstance(data, list) and data and isinstance(data[0], dict):
                row_count = data[0].get("count(*)")
            return {
                "exists": True,
                "dim": dim,
                "row_count": row_count,
                "list_collections": names,
            }
    except Exception as exc:  # noqa: BLE001 - 取证失败要可见，不静默
        return {"exists": None, "dim": None, "row_count": None, "error": f"{type(exc).__name__}: {redact_text(str(exc))[:160]}"}


def _make_incomplete_m3_dir(base_dir: Path, name: str, missing: tuple[str, ...] = ()) -> Path:
    """在仓库内临时目录构造缺头模型目录（小文件占位，不复制 2GB 权重；只用于缺头校验负例）。"""
    directory = base_dir / name
    directory.mkdir(parents=True, exist_ok=True)
    required = (
        "pytorch_model.bin",
        "config.json",
        "tokenizer.json",
        "sentencepiece.bpe.model",
        "sparse_linear.pt",
        "colbert_linear.pt",
    )
    for filename in required:
        if filename in missing:
            continue
        (directory / filename).write_bytes(b"task16-smoke-placeholder")
    return directory


SPARSE_PROBE_PREFIX = "SPARSE_PROBE_JSON="


def _run_sparse_probe(args: argparse.Namespace) -> int:
    """独立进程稀疏探测：仅加载真实 BGE-M3，输出前 3 条种子文档与查询的稠密维度/稀疏事实。"""
    # 与主进程保持完全一致的编码批次（整份种子题库一次 embed_documents），
    # 避免因批大小不同造成浮点累加顺序差异而被误判为跨进程不一致；对比时只取前 3 条。
    all_chunks = seed_records_to_chunks(load_seed_questions(args.seed_path))
    embedder = BGE_M3Embedder(args.m3_path, device=args.device)
    dense_vecs, sparse_weights = embedder.embed_documents([c.text for c in all_chunks])
    seed_chunks = all_chunks[:3]
    query_dense, query_sparse = embedder.embed_query(SMOKE_QUERY)
    payload = {
        "query": {"dense_dim": len(query_dense), **_sparse_fact(query_sparse)},
        "docs": [
            {"chunk_id": chunk.chunk_id, "dense_dim": len(dense), **_sparse_fact(sparse)}
            for chunk, dense, sparse in zip(seed_chunks, dense_vecs, sparse_weights)
        ],
    }
    print(SPARSE_PROBE_PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)
    return 0


def _run_sparse_probes(m3_path: str, device: str, seed_path: str | None) -> dict[str, Any]:
    """启动两次独立子进程执行稀疏探测并返回解析/比对事实（跨进程确定性取证）。"""
    script = str(Path(__file__).resolve())
    runs: list[dict[str, Any]] = []
    for index in range(2):
        cmd = [
            sys.executable,
            script,
            "--probe-sparse-only",
            "--m3-path",
            m3_path,
            "--device",
            device,
        ]
        if seed_path:
            cmd.extend(["--seed-path", seed_path])
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        started = time.perf_counter()
        try:
            completed = subprocess.run(
                cmd,
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=900,
            )
            facts = None
            for line in reversed((completed.stdout or "").splitlines()):
                if line.startswith(SPARSE_PROBE_PREFIX):
                    facts = json.loads(line[len(SPARSE_PROBE_PREFIX) :])
                    break
            runs.append(
                {
                    "run": index + 1,
                    "returncode": completed.returncode,
                    "elapsed_ms": _ms(started),
                    "facts": facts,
                    "stderr_tail": (completed.stderr or "")[-400:],
                }
            )
        except Exception as exc:  # noqa: BLE001 - 子进程失败要可见、不静默
            runs.append(
                {
                    "run": index + 1,
                    "returncode": None,
                    "elapsed_ms": _ms(started),
                    "facts": None,
                    "error": f"{type(exc).__name__}: {redact_text(str(exc))[:200]}",
                }
            )
    first = runs[0]["facts"] if runs and runs[0].get("returncode") == 0 else None
    second = runs[1]["facts"] if len(runs) > 1 and runs[1].get("returncode") == 0 else None
    return {
        "runs": runs,
        "both_ok": bool(first is not None and second is not None),
        "consistent": bool(first is not None and second is not None and first == second),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="task-16 真实 RAG（BGE-M3 稠密+稀疏 + BGE-Reranker-Large + Milvus）冒烟取证")
    parser.add_argument("--m3-path", default=os.environ.get("BGE_M3_MODEL_PATH") or None, help="BGE-M3 本机模型目录")
    parser.add_argument(
        "--reranker-path", default=os.environ.get("BGE_RERANKER_PATH") or None, help="BGE-Reranker-Large 本机模型目录"
    )
    parser.add_argument("--device", default=os.environ.get("EMBEDDING_DEVICE") or "cpu", help="cpu / cuda / cuda:N")
    parser.add_argument("--milvus-uri", default=os.environ.get("MILVUS_URI") or "http://localhost:19530")
    parser.add_argument("--collection", default=os.environ.get("MILVUS_COLLECTION") or "recruit_knowledge_v1")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--seed-path", default=None, help="可选：种子题库路径（默认与生产一致）")
    parser.add_argument(
        "--probe-sparse-only",
        action="store_true",
        help="子进程稀疏探测模式：只加载 BGE-M3，输出前 3 条种子与查询的稀疏事实 JSON（不碰 Milvus）",
    )
    parser.add_argument("--json-out", default=str(ROOT / "docs" / "assets" / "m3" / "task13-rag-real-smoke.json"))
    parser.add_argument(
        "--seed-legacy-hash-first",
        action="store_true",
        help="先用旧哈希 64 维路径重建旧基线集合（只动 --collection 指定集合），用于取证真实 BGE 路径自动 64→1024 重建",
    )
    args = parser.parse_args(argv)

    if args.probe_sparse_only:
        if not args.m3_path:
            parser.error("--probe-sparse-only 必须通过 --m3-path 指定 BGE-M3 目录")
        return _run_sparse_probe(args)

    if not args.m3_path or not args.reranker_path:
        parser.error(
            "必须通过 --m3-path/--reranker-path 或环境变量 BGE_M3_MODEL_PATH/BGE_RERANKER_PATH 指定本机模型目录"
        )

    started_at = datetime.now(timezone.utc).isoformat()
    seed_records = load_seed_questions(args.seed_path)
    seed_chunks = seed_records_to_chunks(seed_records)
    device = str(args.device or "cpu").strip().lower() or "cpu"

    # ---------------- 负例：显式降级（先跑，避免加载 4GB 权重） ----------------
    negative_cases: list[dict[str, Any]] = []
    no_bge = _negative_case(
        "no_bge_configured",
        milvus_uri=None,
        collection=args.collection,
        m3_path=None,
        rr_path=None,
        device="cpu",
    )
    negative_cases.append(no_bge)
    missing = _negative_case(
        "model_path_missing",
        milvus_uri=None,
        collection=args.collection,
        m3_path=str(ROOT / "data" / "no-such-bge-m3"),
        rr_path=str(ROOT / "data" / "no-such-bge-reranker"),
        device="cpu",
    )
    negative_cases.append(missing)
    if not torch.cuda.is_available():
        cuda_missing = _negative_case(
            "cuda_unavailable",
            milvus_uri=None,
            collection=args.collection,
            m3_path=args.m3_path,
            rr_path=args.reranker_path,
            device="cuda",
        )
        negative_cases.append(cuda_missing)

    # 缺 sparse_linear.pt / colbert_linear.pt 负例：仓库内临时小文件目录（不复制 2GB 权重），用完即删
    temp_root = ROOT / "data" / "_task16_smoke_tmp"
    shutil.rmtree(temp_root, ignore_errors=True)
    try:
        sparse_dir = _make_incomplete_m3_dir(temp_root, "m3_missing_sparse", missing=("sparse_linear.pt",))
        missing_sparse = _negative_case(
            "missing_sparse_linear_pt",
            milvus_uri=None,
            collection=args.collection,
            m3_path=str(sparse_dir),
            rr_path=args.reranker_path,
            device="cpu",
        )
        colbert_dir = _make_incomplete_m3_dir(temp_root, "m3_missing_colbert", missing=("colbert_linear.pt",))
        missing_colbert = _negative_case(
            "missing_colbert_linear_pt",
            milvus_uri=None,
            collection=args.collection,
            m3_path=str(colbert_dir),
            rr_path=args.reranker_path,
            device="cpu",
        )
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
    negative_cases.extend([missing_sparse, missing_colbert])

    # 运行期编码失败负例：monkeypatch 工厂内 load_bge_providers 返回会抛错的替身（不碰真实 Milvus）
    orig_loader = load_bge_providers
    runtime_doc: dict[str, Any]
    runtime_query: dict[str, Any]
    try:
        knowledge.load_bge_providers = lambda m3, rr, *, device="cpu": (_DocFailEmbedder(), _StubReranker())  # type: ignore[assignment]
        doc_start = time.perf_counter()
        doc_retriever, doc_info = build_knowledge_retriever(
            _settings(
                milvus_uri=None,
                collection=args.collection,
                m3_path=args.m3_path,
                reranker_path=args.reranker_path,
                device="cpu",
            ),
            seed_path=args.seed_path,
        )
        doc_result = doc_retriever.search(SMOKE_QUERY, top_k=3)
        runtime_doc = {
            "case": "runtime_doc_encode_failure",
            "elapsed_ms": _ms(doc_start),
            "info": doc_info.to_dict(),
            "local_dim": int(getattr(doc_retriever.local, "dim", 0)),
            "result": _result_facts(doc_result, store_dim=int(getattr(doc_retriever.local, "dim", 0))),
        }

        knowledge.load_bge_providers = lambda m3, rr, *, device="cpu": (_QueryFailEmbedder(), _StubReranker())  # type: ignore[assignment]
        query_start = time.perf_counter()
        query_retriever, query_info = build_knowledge_retriever(
            _settings(
                milvus_uri=None,
                collection=args.collection,
                m3_path=args.m3_path,
                reranker_path=args.reranker_path,
                device="cpu",
            ),
            seed_path=args.seed_path,
        )
        query_result = query_retriever.search(SMOKE_QUERY, top_k=3)
        runtime_query = {
            "case": "runtime_query_encode_failure",
            "elapsed_ms": _ms(query_start),
            "info": query_info.to_dict(),
            "local_dim": int(getattr(query_retriever.local, "dim", 0)),
            "result": _result_facts(query_result, store_dim=int(getattr(query_retriever.local, "dim", 0))),
        }
    finally:
        knowledge.load_bge_providers = orig_loader  # type: ignore[assignment]
    negative_cases.extend([runtime_doc, runtime_query])

    no_bge_ok = (
        no_bge["info"]["embedding_backend"] == HASH_BACKEND
        and no_bge["info"]["reranker_backend"] == HASH_BACKEND
        and no_bge["info"]["degraded"] is True
        and no_bge["local_dim"] == 64
        and no_bge["result"]["degraded"] is True
        and no_bge["result"]["embedding_backend"] == HASH_BACKEND
        and no_bge["result"]["reranker_backend"] == HASH_BACKEND
        and NO_BGE_REASON_KEY in no_bge["result"]["degraded_reason"]
    )
    missing_ok = (
        missing["info"]["embedding_backend"] == HASH_BACKEND
        and missing["info"]["degraded"] is True
        and missing["local_dim"] == 64
        and missing["result"]["degraded"] is True
        and MISSING_REASON_KEY in missing["result"]["degraded_reason"]
        and "模型路径不存在" in missing["result"]["degraded_reason"]
    )
    no_bge["check_passed"] = no_bge_ok
    missing["check_passed"] = missing_ok
    for case in negative_cases:
        if case["case"] == "cuda_unavailable":
            case["check_passed"] = (
                case["info"]["embedding_backend"] == HASH_BACKEND
                and case["info"]["degraded"] is True
                and case["local_dim"] == 64
                and "CUDA" in case["result"]["degraded_reason"]
            )

    def _missing_head_ok(case: dict[str, Any], missing_name: str) -> bool:
        """缺头负例判定：原因含缺失文件名、双 backend=hash、本地 64 维且 hits 非空。"""
        info = case["info"]
        result = case["result"]
        reason = str(result.get("degraded_reason") or "")
        info_reason = str(info.get("fallback_reason") or "")
        return (
            info.get("embedding_backend") == HASH_BACKEND
            and info.get("reranker_backend") == HASH_BACKEND
            and info.get("degraded") is True
            and info.get("fallback") is True
            and case["local_dim"] == 64
            and result.get("degraded") is True
            and result.get("embedding_backend") == HASH_BACKEND
            and result.get("reranker_backend") == HASH_BACKEND
            and MISSING_REASON_KEY in reason
            and missing_name in reason
            and missing_name in info_reason
            and int(result.get("hits_count") or 0) >= 1
        )

    missing_sparse["check_passed"] = _missing_head_ok(missing_sparse, "sparse_linear.pt")
    missing_colbert["check_passed"] = _missing_head_ok(missing_colbert, "colbert_linear.pt")
    runtime_doc["check_passed"] = (
        runtime_doc["info"]["embedding_backend"] == HASH_BACKEND
        and runtime_doc["info"]["reranker_backend"] == HASH_BACKEND
        and runtime_doc["info"]["degraded"] is True
        and "BGE 文档编码失败" in str(runtime_doc["info"].get("fallback_reason") or "")
        and runtime_doc["local_dim"] == 64
        and runtime_doc["result"]["degraded"] is True
        and runtime_doc["result"]["embedding_backend"] == HASH_BACKEND
        and runtime_doc["result"]["reranker_backend"] == HASH_BACKEND
        and "BGE 文档编码失败" in str(runtime_doc["result"].get("degraded_reason") or "")
        and int(runtime_doc["result"].get("hits_count") or 0) >= 1
    )
    runtime_query["check_passed"] = (
        runtime_query["info"]["degraded"] is True
        and runtime_query["result"]["degraded"] is True
        and runtime_query["result"]["embedding_backend"] == HASH_BACKEND
        and runtime_query["result"]["reranker_backend"] == HASH_BACKEND
        and "BGE 查询编码失败" in str(runtime_query["result"].get("degraded_reason") or "")
        and int(runtime_query["result"].get("hits_count") or 0) >= 1
    )
    negative_ok = all(bool(case.get("check_passed")) for case in negative_cases)

    # ---------------- 可选：用旧哈希 64 维路径复现旧基线集合（64 维） ----------------
    legacy_baseline: dict[str, Any] | None = None
    if args.seed_legacy_hash_first:
        legacy_start = time.perf_counter()
        old_retriever, old_info = build_knowledge_retriever(
            _settings(
                milvus_uri=args.milvus_uri,
                collection=args.collection,
                m3_path=None,
                reranker_path=None,
                device="cpu",
            ),
            seed_path=args.seed_path,
        )
        old_result = old_retriever.search(SMOKE_QUERY, top_k=3)
        legacy_state = _describe_collection(args.milvus_uri, args.collection)
        legacy_baseline = {
            "purpose": "用旧哈希 64 维路径重建旧基线集合（仅配置集合），验证真实 BGE 路径自动 64→1024 重建",
            "info": old_info.to_dict(),
            "search_backend": old_result.backend,
            "search_embedding_backend": old_result.embedding_backend,
            "search_reranker_backend": old_result.reranker_backend,
            "collection_state": legacy_state,
            "elapsed_ms": _ms(legacy_start),
        }
        old_primary = getattr(old_retriever, "primary", None)
        if old_primary is not None and hasattr(old_primary, "close"):
            old_primary.close()

    # ---------------- 真实路径：模型信息 + 加载耗时 ----------------
    model_facts = {
        "bge_m3": {**describe_model_files(args.m3_path, "bge-m3"), "backend": BGE_M3_BACKEND, "dim": 1024},
        "reranker": {**describe_model_files(args.reranker_path, "reranker"), "backend": BGE_RERANKER_BACKEND},
    }
    clear_bge_provider_cache()
    load_start = time.perf_counter()
    real_embedder, real_reranker = load_bge_providers(args.m3_path, args.reranker_path, device=device)
    model_facts["bge_m3"]["load_ms"] = _ms(load_start)
    model_facts["reranker"]["load_ms"] = model_facts["bge_m3"]["load_ms"]

    timed_embedder = _TimedEmbedder(real_embedder)
    timed_reranker = _TimedReranker(real_reranker)
    # 仅在本脚本内注入计时包装；工厂其余逻辑（Milvus 维度自愈/种子入库/检索/重排/降级）全部走真实实现
    knowledge.load_bge_providers = lambda m3, rr, *, device="cpu": (timed_embedder, timed_reranker)  # type: ignore[assignment]

    before = _describe_collection(args.milvus_uri, args.collection)

    build_start = time.perf_counter()
    retriever, info = build_knowledge_retriever(
        _settings(
            milvus_uri=args.milvus_uri,
            collection=args.collection,
            m3_path=args.m3_path,
            reranker_path=args.reranker_path,
            device=device,
        ),
        seed_path=args.seed_path,
    )
    build_ms = _ms(build_start)
    after_build = _describe_collection(args.milvus_uri, args.collection)

    search_start = time.perf_counter()
    result = retriever.search(SMOKE_QUERY, top_k=args.top_k)
    search_total_ms = _ms(search_start)
    after_search = _describe_collection(args.milvus_uri, args.collection)

    primary = getattr(retriever, "primary", None)
    store = getattr(retriever, "local", None)
    store_dim = len(next(iter(store._dense.values()))) if store is not None and store._dense else None  # noqa: SLF001

    # ---------------- 稀疏事实：主进程 + 两次独立子进程跨进程一致性 ----------------
    first_chunks = seed_chunks[:3]
    main_sparse_facts: dict[str, Any] = {
        "query": {
            "dense_dim": timed_embedder.last_query_dense_dim,
            **timed_embedder.last_query_sparse_fact,
        },
        "docs": [
            {
                "chunk_id": chunk.chunk_id,
                "dense_dim": timed_embedder.doc_dense_dims.get(str(chunk.text), 0),
                **timed_embedder.doc_facts.get(str(chunk.text), {}),
            }
            for chunk in first_chunks
        ],
    }
    sparse_probes = _run_sparse_probes(args.m3_path, device, args.seed_path)
    probe_first = sparse_probes["runs"][0].get("facts") if sparse_probes["runs"] else None
    sparse_keys_doc = ("chunk_id", "dense_dim", "sparse_tokens", "sparse_weight_sum", "sparse_digest")
    sparse_keys_query = ("dense_dim", "sparse_tokens", "sparse_weight_sum", "sparse_digest")
    sparse_cross_ok = bool(
        sparse_probes["both_ok"]
        and sparse_probes["consistent"]
        and isinstance(probe_first, dict)
        and len(probe_first.get("docs") or []) == len(first_chunks)
        and len(main_sparse_facts["docs"]) == len(first_chunks)
        and all(
            main_doc.get("sparse_tokens")
            and all(main_doc.get(key) == probe_doc.get(key) for key in sparse_keys_doc)
            for main_doc, probe_doc in zip(main_sparse_facts["docs"], probe_first.get("docs") or [])
        )
        and all(
            main_sparse_facts["query"].get(key) == (probe_first.get("query") or {}).get(key)
            for key in sparse_keys_query
        )
    )

    # ---------------- 检查项（fail closed，全部基于实测事实） ----------------
    hits = result.hits or []
    rerank_scores = [h.get("rerank_score") for h in hits]
    sparse_scores = [h.get("sparse_score") for h in hits]
    bge_m3_files = model_facts["bge_m3"]
    reranker_files = model_facts["reranker"]
    checks = {
        "negative_cases_explicit_degraded": bool(negative_ok),
        "real_models_loaded": (
            real_embedder.backend == BGE_M3_BACKEND
            and real_embedder.dim == 1024
            and real_embedder.encode_calls >= 1
            and real_reranker.backend == BGE_RERANKER_BACKEND
            and real_reranker.score_calls >= 1
        ),
        "model_files_complete_with_sparse_colbert": (
            bge_m3_files.get("weights_bytes", 0) > 0
            and bge_m3_files.get("sparse_linear_pt_exists") is True
            and int(bge_m3_files.get("sparse_linear_pt_bytes") or 0) > 0
            and bge_m3_files.get("colbert_linear_pt_exists") is True
            and int(bge_m3_files.get("colbert_linear_pt_bytes") or 0) > 0
            and bge_m3_files.get("missing_required_files") == []
            and reranker_files.get("weights_bytes", 0) > 0
            and reranker_files.get("missing_required_files") == []
        ),
        "milvus_backend_real": (
            info.backend == "milvus"
            and info.fallback is False
            and info.degraded is False
            and info.fallback_reason == ""
            and info.embedding_backend == BGE_M3_BACKEND
            and info.reranker_backend == BGE_RERANKER_BACKEND
        ),
        "collection_dim_1024": (
            after_build.get("dim") == 1024
            and after_search.get("dim") == 1024
            and getattr(primary, "dim_after", None) == 1024
        ),
        "seed_indexed": info.indexed_count == len(seed_chunks) and after_search.get("row_count") == len(seed_chunks),
        "search_real_bge_not_degraded": (
            result.backend == "milvus"
            and result.degraded is False
            and result.degraded_reason == ""
            and result.embedding_backend == BGE_M3_BACKEND
            and result.reranker_backend == BGE_RERANKER_BACKEND
        ),
        "hits_reranked_by_real_bge": (
            len(hits) >= 1
            and all(h.get("rerank_mode") == BGE_RERANKER_BACKEND for h in hits)
            and all(isinstance(v, (int, float)) and 0.0 <= float(v) <= 1.0 for v in rerank_scores)
            and rerank_scores == sorted(rerank_scores, reverse=True)
            and all(h.get("score") == h.get("rerank_score") for h in hits)
            and timed_reranker.calls >= 1
            and timed_reranker.pairs >= 1
        ),
        "query_encoded_1024_dim": (
            timed_embedder.query_calls >= 1
            and timed_embedder.query_ms > 0.0
            and timed_embedder.last_query_dense_dim == 1024
            and bool(timed_embedder.query_dense_dims)
            and all(dim == 1024 for dim in timed_embedder.query_dense_dims)
        ),
        "sparse_weights_non_zero": (
            timed_embedder.last_query_sparse_fact.get("sparse_tokens", 0) > 0
            and float(timed_embedder.last_query_sparse_fact.get("sparse_weight_sum", 0.0)) > 0.0
            and all(
                doc.get("dense_dim") == 1024
                and doc.get("sparse_tokens", 0) > 0
                and float(doc.get("sparse_weight_sum", 0.0)) > 0.0
                for doc in main_sparse_facts["docs"]
            )
            and len(hits) >= 1
            and all(isinstance(v, (int, float)) for v in sparse_scores)
            and any(float(v) > 0.0 for v in sparse_scores)
        ),
        "sparse_cross_process_deterministic": sparse_cross_ok,
    }
    if legacy_baseline is not None:
        checks["legacy_64_to_1024_rebuilt"] = (
            legacy_baseline["collection_state"].get("dim") == 64
            and legacy_baseline["info"]["embedding_backend"] == HASH_BACKEND
            and before.get("dim") == 64
            and getattr(primary, "collection_action", None) == "recreated"
            and getattr(primary, "dim_before", None) == 64
            and getattr(primary, "dim_after", None) == 1024
        )
    passed = all(checks.values())

    payload: dict[str, Any] = {
        "task": "task-16",
        "generated_at": started_at,
        "host": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "torch": torch.__version__,
            "cuda_available": bool(torch.cuda.is_available()),
        },
        "inputs": {
            "m3_path": args.m3_path,
            "reranker_path": args.reranker_path,
            "device": device,
            "milvus_uri": args.milvus_uri,
            "collection": args.collection,
            "top_k": args.top_k,
            "query": SMOKE_QUERY,
            "seed_chunks": len(seed_chunks),
        },
        "legacy_baseline": legacy_baseline,
        "models": model_facts,
        "collection": {
            "before": before,
            "after_build": after_build,
            "after_search": after_search,
            "collection_action": getattr(primary, "collection_action", None),
            "dim_before": getattr(primary, "dim_before", None),
            "dim_after": getattr(primary, "dim_after", None),
            "build_ms": build_ms,
        },
        "store_info": info.to_dict(),
        "timings_ms": {
            "model_load": model_facts["bge_m3"]["load_ms"],
            "build_and_index": build_ms,
            "search_total": search_total_ms,
            "embed_documents_total": round(timed_embedder.doc_ms, 2),
            "embed_query_total": round(timed_embedder.query_ms, 2),
            "rerank_total": round(timed_reranker.ms, 2),
        },
        "counters": {
            "embedder_encode_calls": real_embedder.encode_calls,
            "embedder_cache_hits": real_embedder.cache_hits,
            "embedder_doc_calls": timed_embedder.doc_calls,
            "embedder_doc_texts": timed_embedder.doc_texts,
            "embedder_query_calls": timed_embedder.query_calls,
            "reranker_score_calls": real_reranker.score_calls,
            "reranker_pairs": real_reranker.pair_count,
            "reranker_timed_calls": timed_reranker.calls,
            "reranker_timed_pairs": timed_reranker.pairs,
        },
        "store_dim": store_dim,
        "search": _result_facts(result, store_dim=store_dim),
        "sparse": {
            "main_process": main_sparse_facts,
            "cross_process": sparse_probes,
        },
        "negative_cases": negative_cases,
        "checks": checks,
        "passed": passed,
    }

    out_path = Path(args.json_out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001 - 控制台编码不支持时保持原样
        pass
    summary = {
        "passed": passed,
        "checks": checks,
        "collection": payload["collection"],
        "timings_ms": payload["timings_ms"],
        "info": payload["store_info"],
        "hits": [
            {k: h.get(k) for k in ("chunk_id", "score", "rerank_score", "rerank_mode", "sparse_score")} for h in hits
        ],
        "sparse_evidence": {
            "consistent": sparse_cross_ok,
            "query": main_sparse_facts["query"],
            "first_docs": main_sparse_facts["docs"],
            "probe_runs": [
                {"run": r.get("run"), "returncode": r.get("returncode"), "elapsed_ms": r.get("elapsed_ms")}
                for r in sparse_probes["runs"]
            ],
        },
        "negative_cases": [
            {
                "case": c["case"],
                "check_passed": c["check_passed"],
                "embedding_backend": c["info"]["embedding_backend"],
                "reranker_backend": c["info"]["reranker_backend"],
                "degraded": c["result"]["degraded"],
                "local_dim": c["local_dim"],
                "degraded_reason": c["result"]["degraded_reason"],
            }
            for c in negative_cases
        ],
        "json_out": str(out_path),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
