"""task-16：RAG 模型必需头文件校验、运行期显式降级、状态透传与并发保护单测。

覆盖决策 D-RAG-01 / D-RAG-02 / D-RAG-03（服务层）/ D-RAG-04 / D-RAG-06：
- 缺 sparse_linear.pt / colbert_linear.pt 时在加载权重前即报错并显式降级（双 hash、命中非空）；
- 运行期文档编码失败、查询编码失败（异常/空向量）、重排失败均显式降级且不冒充 BGE；
- ``reference_search_for_question`` 返回 ``rag`` 事实并更新进程内最近状态；
- 本地与 Milvus 适配器多读者/多写者并发读写下不抛错、结果自洽；
- pytest 子进程中 ``tests/conftest.py`` 用显式空值挡住外壳 BGE/MILVUS/LLM 环境变量。
"""
from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.services import knowledge, rag_models
from app.services.knowledge import (
    ChunkRecord,
    LocalSeedVectorStore,
    MilvusVectorStore,
    build_knowledge_retriever,
    get_last_rag_status,
    reference_search_for_question,
    reset_last_rag_status,
)
from app.services.knowledge import _resolve_model_providers
from app.services.rag_models import (
    BGE_M3_BACKEND,
    BGE_RERANKER_BACKEND,
    HASH_BACKEND,
    describe_model_files,
)
from tests.test_rag_bge import (
    _FakeEmbedder,
    _FakeMilvus,
    _FakeReranker,
    _chunks,
    _model_dir,
    _settings,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _clean_rag_status():
    """每个用例前后清空进程级最近 RAG 状态，避免用例间互相污染。"""
    reset_last_rag_status()
    yield
    reset_last_rag_status()


# --------------------------------------------------------------------------- #
# D-RAG-01：模型目录必需文件缺失 → 加载前显式降级，不加载权重
# --------------------------------------------------------------------------- #
def test_missing_sparse_linear_degrades_explicitly_before_loading(tmp_path, monkeypatch):
    m3_dir = _model_dir(tmp_path, "m3", "pytorch_model.bin", skip_files=("sparse_linear.pt",))
    rr_dir = _model_dir(tmp_path, "rr", "model.safetensors")
    # 只要校验失败发生在权重加载前，就不应触达默认 loader
    monkeypatch.setattr(
        rag_models,
        "_default_m3_loader",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("缺失必需头文件时不得加载 BGE-M3 权重")),
    )
    monkeypatch.setattr(
        rag_models,
        "_default_reranker_loader",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("缺失必需头文件时不得加载重排权重")),
    )
    view = describe_model_files(m3_dir, "bge-m3")
    assert view["sparse_linear_pt_exists"] is False
    assert view["colbert_linear_pt_exists"] is True
    assert "sparse_linear.pt" in view["missing_required_files"]

    settings = _settings(bge_m3_model_path=str(m3_dir), bge_reranker_path=str(rr_dir))
    retriever, info = build_knowledge_retriever(settings)
    assert info.degraded is True
    assert info.embedding_backend == HASH_BACKEND
    assert info.reranker_backend == HASH_BACKEND
    assert "BGE 模型加载失败" in info.fallback_reason
    assert "sparse_linear.pt" in info.fallback_reason
    assert "embedding_backend=hash" in info.fallback_reason
    assert "reranker_backend=hash" in info.fallback_reason

    res = retriever.search("LangGraph 多步 Agent 工作流", top_k=3)
    assert res.degraded is True
    assert res.embedding_backend == HASH_BACKEND
    assert res.reranker_backend == HASH_BACKEND
    assert "sparse_linear.pt" in res.degraded_reason
    assert res.hits, "缺头降级后仍应返回哈希检索命中，不能空结果糊弄"
    status = get_last_rag_status()
    assert status["degraded"] is True
    assert status["embedding_backend"] == HASH_BACKEND
    assert status["reranker_backend"] == HASH_BACKEND


def test_missing_colbert_linear_degrades_explicitly_with_hits(tmp_path, monkeypatch):
    m3_dir = _model_dir(tmp_path, "m3", "pytorch_model.bin", skip_files=("colbert_linear.pt",))
    rr_dir = _model_dir(tmp_path, "rr", "model.safetensors")
    monkeypatch.setattr(
        rag_models,
        "_default_m3_loader",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("缺失 colbert_linear.pt 时不得加载权重")),
    )
    monkeypatch.setattr(
        rag_models,
        "_default_reranker_loader",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("缺失 colbert_linear.pt 时不得加载重排权重")),
    )
    settings = _settings(bge_m3_model_path=str(m3_dir), bge_reranker_path=str(rr_dir))
    retriever, info = build_knowledge_retriever(settings)
    assert info.degraded is True
    assert info.embedding_backend == HASH_BACKEND
    assert info.reranker_backend == HASH_BACKEND
    assert "colbert_linear.pt" in info.fallback_reason

    res = retriever.search("FastAPI 异步任务", top_k=3)
    assert res.degraded is True
    assert res.embedding_backend == HASH_BACKEND
    assert res.reranker_backend == HASH_BACKEND
    assert "colbert_linear.pt" in res.degraded_reason
    assert res.hits


def test_complete_model_dirs_resolve_bge_providers(tmp_path, monkeypatch):
    m3_dir = _model_dir(tmp_path, "m3", "pytorch_model.bin")
    rr_dir = _model_dir(tmp_path, "rr", "model.safetensors")
    embedder = _FakeEmbedder()
    reranker = _FakeReranker(lambda q, t: 0.7)
    calls: list[tuple] = []

    def fake_loader(m3, rr, *, device="cpu"):
        calls.append((str(m3), str(rr), device))
        return embedder, reranker

    monkeypatch.setattr(knowledge, "load_bge_providers", fake_loader)
    settings = _settings(bge_m3_model_path=str(m3_dir), bge_reranker_path=str(rr_dir), embedding_device="CPU")
    resolved, rr, emb_backend, rr_backend, dim, reason = _resolve_model_providers(settings)
    assert resolved is embedder and rr is reranker
    assert emb_backend == BGE_M3_BACKEND
    assert rr_backend == BGE_RERANKER_BACKEND
    assert dim == 1024
    assert reason == ""
    assert calls and calls[0][0] == str(m3_dir) and calls[0][1] == str(rr_dir) and calls[0][2] == "cpu"

    retriever, info = build_knowledge_retriever(settings)
    assert info.embedding_backend == BGE_M3_BACKEND
    assert info.reranker_backend == BGE_RERANKER_BACKEND
    assert "BGE 模型加载失败" not in info.fallback_reason
    res = retriever.search("LangGraph 多步 Agent 工作流", top_k=3)
    assert res.embedding_backend == BGE_M3_BACKEND
    assert res.reranker_backend == BGE_RERANKER_BACKEND
    assert res.hits and all(h.get("rerank_mode") == BGE_RERANKER_BACKEND for h in res.hits)
    assert embedder.query_texts and reranker.calls


# --------------------------------------------------------------------------- #
# D-RAG-02：运行期文档/查询编码失败、重排失败 → 显式降级且可观察
# --------------------------------------------------------------------------- #
class _DocFailEmbedder(_FakeEmbedder):
    """文档编码阶段抛错，模拟 sparse/colbert 头文件损坏或编码器异常。"""

    def embed_documents(self, texts):
        raise RuntimeError("sparse head exploded")


class _QueryFailEmbedder(_FakeEmbedder):
    """查询编码阶段抛错。"""

    def embed_query(self, text):
        raise RuntimeError("query encode exploded")


class _EmptyQueryEmbedder(_FakeEmbedder):
    """查询编码返回空稠密向量（非法返回）应触发显式降级。"""

    def embed_query(self, text):
        return [], {}


def test_doc_encode_failure_degrades_both_backends_with_hits(tmp_path, monkeypatch):
    m3_dir = _model_dir(tmp_path, "m3", "pytorch_model.bin")
    rr_dir = _model_dir(tmp_path, "rr", "model.safetensors")
    reranker = _FakeReranker()
    monkeypatch.setattr(
        knowledge,
        "load_bge_providers",
        lambda m3, rr, *, device="cpu": (_DocFailEmbedder(), reranker),
    )
    settings = _settings(bge_m3_model_path=str(m3_dir), bge_reranker_path=str(rr_dir))
    retriever, info = build_knowledge_retriever(settings)
    assert info.degraded is True
    assert info.embedding_backend == HASH_BACKEND
    assert info.reranker_backend == HASH_BACKEND
    assert "BGE 文档编码失败，降级哈希 64 维" in info.fallback_reason
    assert "embedding_backend=hash" in info.fallback_reason
    assert "reranker_backend=hash" in info.fallback_reason

    res = retriever.search("LangGraph 多步 Agent 工作流", top_k=3)
    assert res.degraded is True
    assert res.embedding_backend == HASH_BACKEND
    assert res.reranker_backend == HASH_BACKEND
    assert "BGE 文档编码失败，降级哈希 64 维" in res.degraded_reason
    assert res.hits
    assert reranker.calls == [], "文档编码失败降级后不得继续调用真实重排器"
    status = get_last_rag_status()
    assert status["degraded"] is True
    assert status["embedding_backend"] == HASH_BACKEND
    assert status["reranker_backend"] == HASH_BACKEND
    assert "BGE 文档编码失败，降级哈希 64 维" in status["fallback_reason"]


def test_query_encode_failure_degrades_both_backends_and_keeps_hits(tmp_path, monkeypatch):
    m3_dir = _model_dir(tmp_path, "m3", "pytorch_model.bin")
    rr_dir = _model_dir(tmp_path, "rr", "model.safetensors")
    reranker = _FakeReranker()
    monkeypatch.setattr(
        knowledge,
        "load_bge_providers",
        lambda m3, rr, *, device="cpu": (_QueryFailEmbedder(), reranker),
    )
    settings = _settings(bge_m3_model_path=str(m3_dir), bge_reranker_path=str(rr_dir))
    retriever, info = build_knowledge_retriever(settings)
    # 构建阶段文档编码成功：模型信息仍为 BGE（本地适配器因未配置 Milvus 显式标记降级）
    assert info.embedding_backend == BGE_M3_BACKEND
    assert info.reranker_backend == BGE_RERANKER_BACKEND
    assert "BGE 文档编码失败" not in info.fallback_reason

    res = retriever.search("LangGraph 多步 Agent 工作流", top_k=3)
    assert res.degraded is True
    assert res.embedding_backend == HASH_BACKEND
    assert res.reranker_backend == HASH_BACKEND
    assert "BGE 查询编码失败，降级哈希 64 维检索" in res.degraded_reason
    assert "RuntimeError" in res.degraded_reason
    assert res.hits, "查询编码失败降级后仍必须返回非空哈希 hits"
    assert reranker.calls == [], "查询编码失败降级后不得调用真实重排器"
    status = get_last_rag_status()
    assert status["degraded"] is True
    assert status["embedding_backend"] == HASH_BACKEND
    assert status["reranker_backend"] == HASH_BACKEND
    assert "BGE 查询编码失败" in status["degraded_reason"]


def test_query_encode_empty_vector_degrades_explicitly(tmp_path, monkeypatch):
    m3_dir = _model_dir(tmp_path, "m3", "pytorch_model.bin")
    rr_dir = _model_dir(tmp_path, "rr", "model.safetensors")
    reranker = _FakeReranker()
    monkeypatch.setattr(
        knowledge,
        "load_bge_providers",
        lambda m3, rr, *, device="cpu": (_EmptyQueryEmbedder(), reranker),
    )
    settings = _settings(bge_m3_model_path=str(m3_dir), bge_reranker_path=str(rr_dir))
    retriever, _ = build_knowledge_retriever(settings)
    res = retriever.search("多步 Agent 工作流", top_k=3)
    assert res.degraded is True
    assert res.embedding_backend == HASH_BACKEND
    assert res.reranker_backend == HASH_BACKEND
    assert "BGE 查询编码返回空稠密向量" in res.degraded_reason
    assert res.hits
    assert reranker.calls == []


def test_reranker_failure_keeps_bge_embedding_and_records_status(tmp_path, monkeypatch):
    m3_dir = _model_dir(tmp_path, "m3", "pytorch_model.bin")
    rr_dir = _model_dir(tmp_path, "rr", "model.safetensors")

    class _BoomReranker:
        backend = BGE_RERANKER_BACKEND

        def score(self, query, texts):
            raise RuntimeError("reranker oom")

    monkeypatch.setattr(
        knowledge,
        "load_bge_providers",
        lambda m3, rr, *, device="cpu": (_FakeEmbedder(), _BoomReranker()),
    )
    settings = _settings(bge_m3_model_path=str(m3_dir), bge_reranker_path=str(rr_dir))
    retriever, _ = build_knowledge_retriever(settings)
    res = retriever.search("LangGraph 多步 Agent 工作流", top_k=3)
    assert res.degraded is True
    assert res.embedding_backend == BGE_M3_BACKEND
    assert res.reranker_backend == HASH_BACKEND
    assert "BGE 重排失败" in res.degraded_reason
    assert res.hits
    status = get_last_rag_status()
    assert status["degraded"] is True
    assert status["embedding_backend"] == BGE_M3_BACKEND
    assert status["reranker_backend"] == HASH_BACKEND
    assert "BGE 重排失败" in status["degraded_reason"]


# --------------------------------------------------------------------------- #
# D-RAG-03（服务层）：参考检索返回 rag 事实并更新进程内最近状态
# --------------------------------------------------------------------------- #
def test_reference_search_for_question_returns_rag_fact_and_records_status(tmp_path, monkeypatch):
    embedder = _FakeEmbedder()
    reranker = _FakeReranker(lambda q, t: 0.6)
    monkeypatch.setattr(
        knowledge,
        "load_bge_providers",
        lambda m3, rr, *, device="cpu": (embedder, reranker),
    )
    # 用临时完整目录走真实解析分支（不触发真实权重加载：loader 已被替身接管）
    m3_dir = _model_dir(tmp_path, "m3", "pytorch_model.bin")
    rr_dir = _model_dir(tmp_path, "rr", "model.safetensors")
    settings = _settings(bge_m3_model_path=str(m3_dir), bge_reranker_path=str(rr_dir))
    retriever, info = build_knowledge_retriever(settings)
    assert info.embedding_backend == BGE_M3_BACKEND

    result = reference_search_for_question(
        job={"title": "Python 后端工程师", "domain": "后端", "must_have": ["FastAPI"]},
        required_gaps=["异步任务"],
        retriever=retriever,
    )
    assert result["hits"], "本地公开种子题库应返回参考命中"
    rag = result["rag"]
    assert isinstance(rag, dict) and rag["built"] is True
    assert rag["embedding_backend"] == BGE_M3_BACKEND
    assert rag["reranker_backend"] == BGE_RERANKER_BACKEND
    assert rag["reference_count"] == len(result["hits"])
    assert rag["query"]
    status = get_last_rag_status()
    assert status["reference_count"] == len(result["hits"])
    assert status["embedding_backend"] == BGE_M3_BACKEND
    assert status["built"] is True


def test_reference_search_failure_sets_dual_hash_degraded_status(monkeypatch):
    class _BoomRetriever:
        info = type("_Info", (), {"to_dict": lambda self: {}})()

    class _BoomSource:
        def search(self, query, *, limit=5):
            raise RuntimeError("index broken")

    result = reference_search_for_question(
        job={"title": "后端工程师"},
        retriever=_BoomRetriever(),
        source=_BoomSource(),
    )
    assert result["hits"] == []
    rag = result["rag"]
    assert rag["degraded"] is True
    assert rag["embedding_backend"] == HASH_BACKEND
    assert rag["reranker_backend"] == HASH_BACKEND
    assert rag["backend"] == "local_seed"
    assert "参考检索失败" in rag["degraded_reason"]
    status = get_last_rag_status()
    assert status["degraded"] is True
    assert status["embedding_backend"] == HASH_BACKEND
    assert status["reranker_backend"] == HASH_BACKEND
    assert "参考检索失败" in status["degraded_reason"]


# --------------------------------------------------------------------------- #
# D-RAG-04：Local / Milvus 嵌入式存储器的并发读写保护
# --------------------------------------------------------------------------- #
def test_local_store_concurrent_readers_and_writers_are_safe():
    chunks = _chunks()
    store = LocalSeedVectorStore(chunks, embedder=_FakeEmbedder(), reranker=_FakeReranker())
    base = chunks[0]
    errors: list[BaseException] = []
    hits_counts: list[int] = []
    lock = threading.Lock()

    def reader(tid: int) -> None:
        try:
            for i in range(8):
                res = store.search("LangGraph 多步 Agent 工作流" if i % 2 == 0 else "FastAPI 异步任务", top_k=3)
                with lock:
                    hits_counts.append(len(res.hits))
        except BaseException as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    def writer(tid: int) -> None:
        try:
            for i in range(8):
                extra = dataclasses.replace(
                    base,
                    chunk_id=f"conc:{tid}",
                    doc_id=f"conc-doc:{tid}",
                    version=i,
                    text=f"{base.text}\n并发写入版本 {tid}-{i} LangGraph FastAPI",
                )
                store.index_docs([extra])
        except BaseException as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    with ThreadPoolExecutor(max_workers=7) as pool:
        futures = [pool.submit(reader, i) for i in range(4)] + [pool.submit(writer, i) for i in range(3)]
        for fut in futures:
            fut.result(timeout=30)
    assert errors == [], f"并发读写出现异常: {errors!r}"
    assert len(hits_counts) == 32 and all(c >= 1 for c in hits_counts)
    assert store.indexed_count == len(chunks) + 3


def test_milvus_store_concurrent_readers_and_writers_are_safe():
    chunks = _chunks()
    fake = _FakeMilvus()
    store = MilvusVectorStore(
        "http://milvus.test",
        collection="recruit_knowledge_v1",
        embedder=_FakeEmbedder(),
        reranker=_FakeReranker(lambda q, t: 0.4),
        client=fake.client(),
    )
    store.ensure_collection()
    store.index_docs(chunks)
    store.load_mirror()
    base = chunks[0]
    errors: list[BaseException] = []
    hits_counts: list[int] = []
    lock = threading.Lock()

    def reader() -> None:
        try:
            for i in range(5):
                res = store.search(
                    "LangGraph 多步 Agent 工作流" if i % 2 == 0 else "SQL 慢查询优化",
                    top_k=3,
                    rag_cfg={"cliff": {}},
                )
                with lock:
                    hits_counts.append(len(res.hits))
        except BaseException as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    def writer(tid: int) -> None:
        try:
            for i in range(4):
                extra = dataclasses.replace(
                    base,
                    chunk_id=f"mconc:{tid}",
                    doc_id=f"mconc-doc:{tid}",
                    version=i,
                    text=f"{base.text}\nMilvus 并发写入 {tid}-{i} LangGraph FastAPI",
                )
                store.index_docs([extra])
        except BaseException as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    with ThreadPoolExecutor(max_workers=7) as pool:
        futures = [pool.submit(reader) for _ in range(4)] + [pool.submit(writer, i) for i in range(3)]
        for fut in futures:
            fut.result(timeout=30)
    assert errors == [], f"Milvus 适配器并发读写出现异常: {errors!r}"
    assert len(hits_counts) == 20 and all(c >= 1 for c in hits_counts)
    assert len(store._mirror) == len(chunks) + 3  # noqa: SLF001 - 校验镜像最终计数


# --------------------------------------------------------------------------- #
# D-RAG-06：conftest 用显式空值覆盖外壳环境，避免外部配置泄漏进测试
# --------------------------------------------------------------------------- #
def test_conftest_blocks_leaked_shell_env_in_fresh_subprocess(tmp_path):
    env = os.environ.copy()
    env.update(
        {
            "LLM_MODE": "real",
            "LLM_API_KEY": "sk-should-not-leak",
            "LLM_BASE_URL": "https://leak.example.com",
            "BGE_M3_MODEL_PATH": str(tmp_path / "leak-bge-m3"),
            "BGE_RERANKER_PATH": str(tmp_path / "leak-reranker"),
            "EMBEDDING_DEVICE": "cuda",
            "MILVUS_URI": "http://127.0.0.1:19530",
            "MIANSHIYA_ENABLED": "true",
            "PYTHONPATH": str(REPO_ROOT),
            "PYTHONUTF8": "1",
        }
    )
    code = (
        "import json, tests.conftest as c\n"
        "from app.core.settings import load_settings\n"
        "s = load_settings(env_file=None)\n"
        "print('RAG_ENV=' + json.dumps({"
        "'llm_mode': getattr(s.llm_mode, 'value', str(s.llm_mode)),"
        "'api_key': s.llm_api_key,"
        "'bge': s.bge_m3_model_path,"
        "'rr': s.bge_reranker_path,"
        "'device': s.embedding_device,"
        "'milvus': s.milvus_uri,"
        "'mianshiya': s.mianshiya_enabled"
        "}, ensure_ascii=False))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 0, f"子进程失败: stdout={proc.stdout!r} stderr={proc.stderr!r}"
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("RAG_ENV=")), "")
    assert line, f"未找到 RAG_ENV 输出: {proc.stdout!r}"
    facts = json.loads(line.split("=", 1)[1])
    assert facts["llm_mode"] == "mock"
    assert facts["api_key"] in (None, "")
    assert facts["bge"] in (None, "")
    assert facts["rr"] in (None, "")
    assert facts["device"] == "cpu"
    assert facts["milvus"] in (None, "")
    assert facts["mianshiya"] is False
