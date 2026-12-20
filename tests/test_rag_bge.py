"""task-13：真实 BGE-M3 / BGE-Reranker-Large 适配、Milvus 集合维度自愈与显式降级单测。

本文件不加载真实重模型：torch/FlagEmbedding 统一用注入替身验证协议、维度、重排与降级口径；
真实模型加载与 Milvus 1024 维检索由 ``scripts/rag_real_smoke.py`` 提供可复核证据。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.core.settings import Settings, load_settings
from app.domain.enums import LLMMode
from app.services import knowledge
from app.services import rag_models
from app.services.knowledge import (
    ChunkRecord,
    KnowledgeRetriever,
    LocalSeedVectorStore,
    MilvusVectorStore,
    RetrievalResult,
    VectorStoreError,
    VectorStoreInfo,
    build_knowledge_retriever,
    load_seed_questions,
    seed_records_to_chunks,
)
from app.services.rag_models import (
    BGE_M3_BACKEND,
    BGE_M3_DIM,
    BGE_RERANKER_BACKEND,
    HASH_BACKEND,
    BGE_M3Embedder,
    BGE_Reranker,
    EmbeddingProvider,
    RagModelError,
    RerankProvider,
    clear_bge_provider_cache,
    describe_model_files,
    load_bge_providers,
)

pytestmark = pytest.mark.unit

_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")


# --------------------------------------------------------------------------- #
# 测试替身：确定性 1024 维嵌入 / 可编排重排 / 内存 Milvus REST v2 假服务
# --------------------------------------------------------------------------- #
def _fake_dim_vec(text: str, dim: int) -> list[float]:
    """按 token 哈希投影到 dim 维并 L2 归一化（仅用于测试，模拟 BGE-M3 维度契约）。"""
    vec = [0.0] * dim
    for tok in _TOKEN_RE.findall(text.lower()):
        digest = hashlib.md5(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "big") % dim
        vec[idx] += 1.0 if digest[4] % 2 == 0 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 8) for v in vec]


def _fake_sparse(text: str) -> dict[str, float]:
    counts: dict[str, float] = {}
    for tok in _TOKEN_RE.findall(text.lower()):
        counts[tok] = counts.get(tok, 0.0) + 1.0
    norm = math.sqrt(sum(v * v for v in counts.values())) or 1.0
    return {k: round(v / norm, 8) for k, v in counts.items()}


class _FakeEmbedder:
    """遵守 EmbeddingProvider 协议的测试替身（1024 维，不加载真实模型）。"""

    backend = BGE_M3_BACKEND
    dim = BGE_M3_DIM

    def __init__(self) -> None:
        self.doc_batches: list[list[str]] = []
        self.query_texts: list[str] = []

    def embed_documents(self, texts):
        batch = list(texts)
        self.doc_batches.append(batch)
        return ([_fake_dim_vec(t, self.dim) for t in batch], [_fake_sparse(t) for t in batch])

    def embed_query(self, text):
        self.query_texts.append(text)
        return _fake_dim_vec(text, self.dim), _fake_sparse(text)


class _FakeReranker:
    """遵守 RerankProvider 协议的测试替身：按 score_fn 输出 0–1 分并记录调用。"""

    backend = BGE_RERANKER_BACKEND

    def __init__(self, score_fn=None) -> None:
        self.score_fn = score_fn or (lambda query, text: 0.5)
        self.calls: list[tuple[str, list[str]]] = []

    def score(self, query, texts):
        items = list(texts)
        self.calls.append((query, items))
        return [float(self.score_fn(query, t)) for t in items]


def _json_resp(obj: dict) -> httpx.Response:
    return httpx.Response(200, json=obj)


class _FakeMilvus:
    """Milvus REST v2 内存假服务：支持 list/has/describe/create/drop/insert/delete/query/search。"""

    def __init__(self, initial: dict[str, dict] | None = None) -> None:
        self.collections: dict[str, dict] = {}
        for name, spec in (initial or {}).items():
            self.collections[name] = {"dim": int(spec["dim"]), "rows": dict(spec.get("rows") or {})}
        self.calls: list[tuple[str, dict]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        payload = json.loads(request.content.decode("utf-8") or "{}")
        self.calls.append((path, payload))
        if path == "/v2/vectordb/collections/list":
            return _json_resp({"code": 0, "data": list(self.collections)})
        if path == "/v2/vectordb/collections/has":
            return _json_resp({"code": 0, "data": {"has": payload["collectionName"] in self.collections}})
        if path == "/v2/vectordb/collections/describe":
            col = self.collections.get(payload["collectionName"])
            if col is None:
                return _json_resp({"code": 100, "message": "collection not found"})
            return _json_resp(
                {
                    "code": 0,
                    "data": {
                        "collectionName": payload["collectionName"],
                        "fields": [
                            {
                                "name": "dense_vector",
                                "type": "FloatVector",
                                "params": [{"key": "dim", "value": str(col["dim"])}],
                            }
                        ],
                    },
                }
            )
        if path == "/v2/vectordb/collections/create":
            name = payload["collectionName"]
            fields = payload["schema"]["fields"]
            dim = int(next(f for f in fields if f["fieldName"] == "dense_vector")["elementTypeParams"]["dim"])
            self.collections[name] = {"dim": dim, "rows": {}}
            return _json_resp({"code": 0, "data": {}})
        if path == "/v2/vectordb/collections/drop":
            self.collections.pop(payload["collectionName"], None)
            return _json_resp({"code": 0, "data": {}})
        if path == "/v2/vectordb/entities/insert":
            col = self.collections[payload["collectionName"]]
            for row in payload["data"]:
                if len(row["dense_vector"]) != col["dim"]:
                    return _json_resp({"code": 1100, "message": "vector dimension mismatch"})
                col["rows"][row["chunk_id"]] = row
            return _json_resp({"code": 0, "data": {"insertCount": len(payload["data"])}})
        if path == "/v2/vectordb/entities/delete":
            col = self.collections[payload["collectionName"]]
            for cid in re.findall(r'"([^"]+)"', payload.get("filter", "")):
                col["rows"].pop(cid, None)
            return _json_resp({"code": 0, "data": {}})
        if path == "/v2/vectordb/entities/query":
            col = self.collections[payload["collectionName"]]
            rows = list(col["rows"].values())
            expr = payload.get("filter", "")
            cid_match = re.search(r'chunk_id == "([^"]+)"', expr)
            if cid_match:
                rows = [r for r in rows if r.get("chunk_id") == cid_match.group(1)]
            fields = payload.get("outputFields") or []
            return _json_resp({"code": 0, "data": [{k: r.get(k) for k in fields if k in r} for r in rows]})
        if path == "/v2/vectordb/entities/search":
            col = self.collections[payload["collectionName"]]
            q = payload["data"][0]
            if len(q) != col["dim"]:
                return _json_resp(
                    {"code": 1100, "message": f"query dim {len(q)} != collection dim {col['dim']}"}
                )
            expr = payload.get("filter", "")
            rows = list(col["rows"].values())
            if 'status == "published"' in expr:
                rows = [r for r in rows if r.get("doc_type") != "question" or r.get("status") == "published"]
            scored = [
                (sum(a * b for a, b in zip(q, r["dense_vector"])), r)
                for r in rows
            ]
            scored.sort(key=lambda t: (-t[0], t[1]["chunk_id"]))
            limit = int(payload.get("limit", 10))
            data = [
                {
                    "chunk_id": r["chunk_id"],
                    "distance": round(float(dist), 6),
                    "entity": {"chunk_id": r["chunk_id"]},
                }
                for dist, r in scored[:limit]
            ]
            return _json_resp({"code": 0, "data": data})
        return httpx.Response(404, json={"code": 404, "message": f"unknown path {path}"})

    def client(self) -> httpx.Client:
        return httpx.Client(base_url="http://milvus.test", transport=httpx.MockTransport(self.handler))


def _settings(**overrides) -> SimpleNamespace:
    base = dict(
        milvus_uri=None,
        milvus_collection="recruit_knowledge_v1",
        mianshiya_enabled=False,
        config_dir=None,
        bge_m3_model_path=None,
        bge_reranker_path=None,
        embedding_device="cpu",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _chunks() -> list[ChunkRecord]:
    return seed_records_to_chunks(load_seed_questions())


def _model_dir(
    tmp_path: Path,
    name: str,
    weights_file: str,
    size: int = 16,
    *,
    with_sidecars: bool = True,
    skip_files: tuple[str, ...] = (),
) -> Path:
    """创建校验用模型目录：默认补齐 BGE-M3 必需文件；负例可显式跳过某些文件。"""
    directory = tmp_path / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / weights_file).write_bytes(b"w" * size)
    if with_sidecars:
        required = ("sparse_linear.pt", "colbert_linear.pt", "config.json", "tokenizer.json", "sentencepiece.bpe.model")
        for filename in required:
            if filename in skip_files:
                continue
            (directory / filename).write_bytes(b"m" * 8)
    return directory


# --------------------------------------------------------------------------- #
# 设置项：BGE 环境变量读取与旧构造兼容
# --------------------------------------------------------------------------- #
def test_settings_bge_env_and_legacy_constructor(tmp_path, monkeypatch):
    for key in ("BGE_M3_MODEL_PATH", "BGE_RERANKER_PATH", "EMBEDDING_DEVICE"):
        monkeypatch.delenv(key, raising=False)
    missing_env = tmp_path / "missing.env"
    defaults = load_settings(env_file=missing_env)
    assert defaults.bge_m3_model_path is None
    assert defaults.bge_reranker_path is None
    assert defaults.embedding_device == "cpu"

    monkeypatch.setenv("BGE_M3_MODEL_PATH", " /models/bge-m3 ")
    monkeypatch.setenv("BGE_RERANKER_PATH", " /models/bge-reranker ")
    monkeypatch.setenv("EMBEDDING_DEVICE", " CUDA:0 ")
    loaded = load_settings(env_file=missing_env)
    assert loaded.bge_m3_model_path == "/models/bge-m3"
    assert loaded.bge_reranker_path == "/models/bge-reranker"
    assert loaded.embedding_device == "cuda:0"

    # 旧构造方式必须继续兼容（新字段均有默认值）
    legacy = Settings(
        llm_mode=LLMMode.MOCK,
        database_url="sqlite+aiosqlite:///data/recruit.sqlite",
        checkpoint_db_path="data/checkpoints.sqlite",
        sqlite_busy_timeout_ms=5000,
        local_object_dir="data/objects",
        redis_url=None,
        config_dir=Path("config"),
    )
    assert legacy.bge_m3_model_path is None
    assert legacy.bge_reranker_path is None
    assert legacy.embedding_device == "cpu"


# --------------------------------------------------------------------------- #
# 模型路径/设备/权重文件校验 + describe_model_files
# --------------------------------------------------------------------------- #
def test_model_path_validation_and_weight_whitelist(tmp_path):
    missing = tmp_path / "no_such_model"
    with pytest.raises(RagModelError, match="模型路径不存在"):
        BGE_M3Embedder(missing)
    with pytest.raises(RagModelError, match="模型路径不存在"):
        BGE_Reranker(missing)

    empty_dir = tmp_path / "empty_model"
    empty_dir.mkdir()
    with pytest.raises(RagModelError, match="缺少可用权重文件"):
        BGE_M3Embedder(empty_dir)
    with pytest.raises(RagModelError, match="缺少可用权重文件"):
        BGE_Reranker(empty_dir)

    # reranker 只接受 model.safetensors / pytorch_model.bin，不能被 618KB onnx 权重糊弄
    onnx_dir = tmp_path / "onnx_only"
    (onnx_dir / "onnx").mkdir(parents=True)
    (onnx_dir / "onnx" / "model.onnx").write_bytes(b"o" * 32)
    with pytest.raises(RagModelError, match="缺少可用权重文件"):
        BGE_Reranker(onnx_dir)
    with pytest.raises(RagModelError, match="缺少可用权重文件"):
        describe_model_files(onnx_dir, "reranker")

    with pytest.raises(RagModelError, match="EMBEDDING_DEVICE 非法"):
        BGE_M3Embedder(_model_dir(tmp_path, "bad_dev", "pytorch_model.bin"), device="tpu")
    with pytest.raises(RagModelError, match="未知模型类型"):
        describe_model_files(empty_dir, "unknown")

    m3_dir = _model_dir(tmp_path, "bge-m3", "pytorch_model.bin", size=64)
    rr_dir = _model_dir(tmp_path, "bge-reranker", "model.safetensors", size=32)
    m3_view = describe_model_files(m3_dir, "bge-m3")
    rr_view = describe_model_files(rr_dir, "reranker")
    assert m3_view["weights_file"] == "pytorch_model.bin"
    assert m3_view["weights_bytes"] == 64
    assert rr_view["weights_file"] == "model.safetensors"
    assert rr_view["weights_bytes"] == 32


# --------------------------------------------------------------------------- #
# BGE_M3Embedder：1024 维归一化 + 稀疏权重 + 缓存 + 失败可读
# --------------------------------------------------------------------------- #
class _FakeM3Model:
    def __init__(self, dim: int = BGE_M3_DIM, fail_encode: bool = False) -> None:
        self.dim = dim
        self.fail_encode = fail_encode
        self.calls: list[dict] = []

    def encode(self, sentences, **kwargs):
        self.calls.append({"sentences": list(sentences), "kwargs": kwargs})
        if self.fail_encode:
            raise RuntimeError("encoder exploded")
        if self.dim != BGE_M3_DIM:
            return {
                "dense_vecs": [[1.0, 0.0] for _ in sentences],
                "lexical_weights": [{"1": 0.5} for _ in sentences],
            }
        return {
            "dense_vecs": [[3.0, 4.0] + [0.0] * (BGE_M3_DIM - 2) for _ in sentences],
            "lexical_weights": [{"101": 0.5, "202": 0.0, "303": 0.25} for _ in sentences],
        }


def test_bge_m3_embedder_dim_sparse_cache_and_errors(tmp_path):
    model_dir = _model_dir(tmp_path, "m3", "pytorch_model.bin")
    fake_model = _FakeM3Model()
    loaded: list[tuple] = []

    def loader(directory, device, use_fp16):
        loaded.append((directory, device, use_fp16))
        return fake_model

    embedder = BGE_M3Embedder(model_dir, model_loader=loader)
    assert isinstance(embedder, EmbeddingProvider)
    assert embedder.backend == "bge-m3"
    assert embedder.dim == 1024
    assert embedder.weights_file.name == "pytorch_model.bin"
    assert loaded == []  # 构造阶段不加载模型（懒加载）

    dens, spars = embedder.embed_documents(["文档一", "文档二"])
    assert len(dens) == 2 and len(dens[0]) == 1024
    assert dens[0][0] == 0.6 and dens[0][1] == 0.8  # (3,4) 归一化
    assert spars[0] == {"101": 0.5, "303": 0.25}  # 过滤 0 权重
    assert loaded == [(model_dir, "cpu", False)]
    assert fake_model.calls[0]["sentences"] == ["文档一", "文档二"]
    assert fake_model.calls[0]["kwargs"]["return_dense"] is True
    assert fake_model.calls[0]["kwargs"]["return_sparse"] is True
    assert fake_model.calls[0]["kwargs"]["return_colbert_vecs"] is False

    # 同文本走缓存，不重复调用模型；新文本只编码缺失项
    embedder.embed_query("文档一")
    embedder.embed_documents(["文档一", "文档二"])
    assert len(fake_model.calls) == 1
    assert embedder.cache_hits >= 3
    q_dense, q_sparse = embedder.embed_query("全新查询")
    assert len(q_dense) == 1024 and q_sparse == {"101": 0.5, "303": 0.25}
    assert fake_model.calls[-1]["sentences"] == ["全新查询"]

    bad_dim = BGE_M3Embedder(model_dir, model_loader=lambda d, dev, fp: _FakeM3Model(dim=2))
    with pytest.raises(RagModelError, match="稠密向量维度异常"):
        bad_dim.embed_query("x")

    broken = BGE_M3Embedder(model_dir, model_loader=lambda d, dev, fp: _FakeM3Model(fail_encode=True))
    with pytest.raises(RagModelError, match="BGE-M3 编码失败"):
        broken.embed_query("x")

    def bad_loader(d, dev, fp):
        raise RuntimeError("checkpoint corrupted")

    failed = BGE_M3Embedder(model_dir, model_loader=bad_loader)
    with pytest.raises(RagModelError, match="BGE-M3 加载失败"):
        failed.warmup()


# --------------------------------------------------------------------------- #
# BGE_Reranker：sigmoid 0–1 口径、clamp、条数校验与失败可读
# --------------------------------------------------------------------------- #
class _FakeCrossEncoder:
    def __init__(self, raw) -> None:
        self.raw = raw
        self.calls: list[list[tuple[str, str]]] = []

    def compute_score(self, pairs):
        self.calls.append(list(pairs))
        if isinstance(self.raw, Exception):
            raise self.raw
        return self.raw


def test_bge_reranker_clamp_pairs_and_failures(tmp_path):
    model_dir = _model_dir(tmp_path, "reranker", "model.safetensors")
    fake = _FakeCrossEncoder([0.2, 1.7, -0.3])
    reranker = BGE_Reranker(model_dir, reranker_loader=lambda d, dev, fp: fake)
    assert isinstance(reranker, RerankProvider)
    assert reranker.backend == "bge-reranker-large"
    assert reranker.weights_file.name == "model.safetensors"
    assert reranker.score("q", []) == []
    assert fake.calls == []  # 空候选不触发模型

    scores = reranker.score("查询", ["a", "b", "c"])
    assert scores == [0.2, 1.0, 0.0]
    assert fake.calls[0] == [("查询", "a"), ("查询", "b"), ("查询", "c")]
    assert reranker.score_calls == 1
    assert reranker.pair_count == 3

    single = BGE_Reranker(model_dir, reranker_loader=lambda d, dev, fp: _FakeCrossEncoder(0.75))
    assert single.score("q", ["only"]) == [0.75]

    mismatch = BGE_Reranker(model_dir, reranker_loader=lambda d, dev, fp: _FakeCrossEncoder([0.1]))
    with pytest.raises(RagModelError, match="条数不匹配"):
        mismatch.score("q", ["a", "b"])

    boom = BGE_Reranker(
        model_dir, reranker_loader=lambda d, dev, fp: _FakeCrossEncoder(RuntimeError("cuda oom"))
    )
    with pytest.raises(RagModelError, match="打分失败"):
        boom.score("q", ["a"])

    def bad_loader(d, dev, fp):
        raise OSError("no such checkpoint")

    failed = BGE_Reranker(model_dir, reranker_loader=bad_loader)
    with pytest.raises(RagModelError, match="BGE-Reranker-Large 加载失败"):
        failed.warmup()


def test_load_bge_providers_caches_by_dir_and_device(tmp_path, monkeypatch):
    clear_bge_provider_cache()
    m3_dir = _model_dir(tmp_path, "m3", "pytorch_model.bin")
    rr_dir = _model_dir(tmp_path, "rr", "model.safetensors")
    calls = {"m3": 0, "rr": 0}

    monkeypatch.setattr(rag_models, "_default_m3_loader", lambda d, dev, fp: calls.__setitem__("m3", calls["m3"] + 1) or _FakeM3Model())
    monkeypatch.setattr(
        rag_models,
        "_default_reranker_loader",
        lambda d, dev, fp: calls.__setitem__("rr", calls["rr"] + 1) or _FakeCrossEncoder([0.5]),
    )
    try:
        first = load_bge_providers(m3_dir, rr_dir, device="cpu")
        second = load_bge_providers(m3_dir, rr_dir, device="CPU")
        assert first[0] is second[0] and first[1] is second[1]
        assert calls == {"m3": 1, "rr": 1}

        with pytest.raises(RagModelError, match="模型路径不存在"):
            load_bge_providers(tmp_path / "missing", rr_dir)
        with pytest.raises(RagModelError, match="模型路径不存在"):
            load_bge_providers(m3_dir, tmp_path / "missing")

        clear_bge_provider_cache()
        third = load_bge_providers(m3_dir, rr_dir, device="cpu")
        assert third[0] is not first[0]
        assert calls == {"m3": 2, "rr": 2}
    finally:
        clear_bge_provider_cache()


# --------------------------------------------------------------------------- #
# 本地适配器：BGE 真实路径契约 + 显式降级
# --------------------------------------------------------------------------- #
def test_local_store_real_bge_1024_dim_and_reranker_order():
    chunks = _chunks()
    embedder = _FakeEmbedder()
    reranker = _FakeReranker(lambda q, t: 0.95 if "LangGraph" in t else 0.05)
    store = LocalSeedVectorStore(chunks, embedder=embedder, reranker=reranker)
    assert store.dim == 1024
    assert store.embedding_backend == "bge-m3"
    assert store.reranker_backend == "bge-reranker-large"
    assert len(store._dense) == len(chunks)
    assert all(len(vec) == 1024 for vec in store._dense.values())
    assert len(embedder.doc_batches) == 1 and len(embedder.doc_batches[0]) == len(chunks)

    stats = store.index_docs(chunks)
    assert stats["unchanged"] == len(chunks)
    assert len(embedder.doc_batches) == 1  # 幂等：未变更不重复编码

    res = store.search("LangGraph 多步 Agent 工作流", top_k=3, rag_cfg={"cliff": {}})
    assert res.embedding_backend == "bge-m3"
    assert res.reranker_backend == "bge-reranker-large"
    assert res.degraded is True  # 本地适配器仍显式标记非 Milvus
    assert "未启用 Milvus" in res.degraded_reason
    assert res.hits, "应至少返回 1 条命中"
    assert "LangGraph" in res.hits[0]["text"]
    assert res.hits[0]["rerank_mode"] == "bge-reranker-large"
    assert [h["rerank_score"] for h in res.hits] == sorted(
        (h["rerank_score"] for h in res.hits), reverse=True
    )
    assert all(h["score"] == h["rerank_score"] for h in res.hits)
    assert all(0.0 <= h["rerank_score"] <= 1.0 for h in res.hits)
    assert all("dense_score" in h and "sparse_score" in h for h in res.hits)
    assert reranker.calls and reranker.calls[0][0] == "LangGraph 多步 Agent 工作流"
    assert embedder.query_texts and embedder.query_texts[0] == "LangGraph 多步 Agent 工作流"

    # 断崖截断在真实重排分上生效：0.95 与 0.05 差值 >= 0.5，min_top_k=1 时截断为 1 条
    cut = store.search(
        "LangGraph 多步 Agent 工作流",
        top_k=5,
        rag_cfg={"cliff": {"abs_gap": 0.5, "rel_gap": 0.25, "min_top_k": 1, "max_top_k": 10}},
    )
    assert len(cut.hits) == 1
    assert cut.cliff["cutoff_at"] == 1
    assert cut.cliff["kept"] == 1


def test_local_store_reranker_failure_degrades_explicitly():
    chunks = _chunks()

    class _BoomReranker:
        backend = BGE_RERANKER_BACKEND

        def score(self, query, texts):
            raise RuntimeError("reranker oom")

    store = LocalSeedVectorStore(chunks, embedder=_FakeEmbedder(), reranker=_BoomReranker())
    res = store.search("LangGraph 多步 Agent 工作流", top_k=3, rag_cfg={"cliff": {}})
    assert res.degraded is True
    assert "BGE 重排失败" in res.degraded_reason
    assert "RuntimeError" in res.degraded_reason
    assert res.embedding_backend == "bge-m3"  # 嵌入仍为真实 BGE
    assert res.reranker_backend == "hash"  # 重排已降级，绝不冒充 bge-reranker-large
    assert res.hits
    assert all(h["rerank_mode"] == "formula" for h in res.hits)
    assert all(0.0 <= h["rerank_score"] <= 1.0 for h in res.hits)

    class _ShortReranker:
        backend = BGE_RERANKER_BACKEND

        def score(self, query, texts):
            return [0.5]

    short = LocalSeedVectorStore(chunks, embedder=_FakeEmbedder(), reranker=_ShortReranker())
    res2 = short.search("LangGraph", top_k=3, rag_cfg={"cliff": {}})
    assert "BGE 重排失败" in res2.degraded_reason
    assert "数量不匹配" in res2.degraded_reason
    assert res2.reranker_backend == "hash"


def test_hash_path_and_result_facts_are_distinguishable():
    chunks = _chunks()
    store = LocalSeedVectorStore(chunks)
    assert store.dim == 64
    assert store.embedding_backend == "hash"
    assert store.reranker_backend == "hash"
    res = store.search("LangGraph 多步 Agent 工作流", top_k=3)
    assert res.degraded is True
    assert res.embedding_backend == "hash"
    assert res.reranker_backend == "hash"
    assert "哈希 64 维降级路径" in res.degraded_reason
    assert all(h["rerank_mode"] == "formula" for h in res.hits)
    assert all(len(v) == 64 for v in store._dense.values())

    info = VectorStoreInfo(backend="local_seed", fallback=True, degraded=True)
    info_dict = info.to_dict()
    assert info_dict["embedding_backend"] == "hash"
    assert info_dict["reranker_backend"] == "hash"
    result_dict = RetrievalResult(query="q").to_dict()
    assert result_dict["embedding_backend"] == "hash"
    assert result_dict["reranker_backend"] == "hash"


# --------------------------------------------------------------------------- #
# 工厂：各类显式降级负例 / BGE 注入 / Milvus 接入
# --------------------------------------------------------------------------- #
def test_factory_without_bge_is_explicit_hash_degraded():
    retriever, info = build_knowledge_retriever(_settings())
    assert info.backend == "local_seed"
    assert info.fallback is True and info.degraded is True
    assert info.embedding_backend == "hash"
    assert info.reranker_backend == "hash"
    assert "未配置 MILVUS_URI" in info.fallback_reason
    assert "BGE_M3_MODEL_PATH" in info.fallback_reason
    assert info.to_dict()["embedding_backend"] == "hash"

    res = retriever.search("LangGraph 多步 Agent 工作流", top_k=3)
    assert res.backend == "local_seed"
    assert res.degraded is True
    assert res.embedding_backend == "hash"
    assert "BGE_M3_MODEL_PATH" in res.degraded_reason
    assert len(res.hits) >= 1


def test_factory_bge_load_failure_and_partial_config_degrade(tmp_path):
    retriever, info = build_knowledge_retriever(
        _settings(
            bge_m3_model_path=str(tmp_path / "missing_m3"),
            bge_reranker_path=str(tmp_path / "missing_rr"),
        )
    )
    assert info.backend == "local_seed"
    assert info.degraded is True
    assert info.embedding_backend == "hash"
    assert info.reranker_backend == "hash"
    assert "BGE 模型加载失败" in info.fallback_reason
    assert "模型路径不存在" in info.fallback_reason
    assert "未配置 MILVUS_URI" in info.fallback_reason
    res = retriever.search("LangGraph", top_k=3)
    assert res.embedding_backend == "hash"
    assert res.degraded is True
    assert res.hits and all(len(h.get("text", "")) >= 0 for h in res.hits)

    _, partial_info = build_knowledge_retriever(
        _settings(bge_m3_model_path=str(tmp_path / "missing_m3"), bge_reranker_path=None)
    )
    assert partial_info.embedding_backend == "hash"
    assert "缺少 BGE_RERANKER_PATH" in partial_info.fallback_reason
    assert "BGE 模型加载失败" not in partial_info.fallback_reason


def test_factory_with_bge_providers_and_no_milvus_keeps_real_backends(monkeypatch):
    embedder = _FakeEmbedder()
    reranker = _FakeReranker(lambda q, t: 0.8 if "LangGraph" in t else 0.1)
    calls: list[tuple] = []

    def fake_loader(m3_path, rr_path, *, device="cpu"):
        calls.append((m3_path, rr_path, device))
        return embedder, reranker

    monkeypatch.setattr(knowledge, "load_bge_providers", fake_loader)
    retriever, info = build_knowledge_retriever(
        _settings(bge_m3_model_path="/models/m3", bge_reranker_path="/models/rr", embedding_device="cpu")
    )
    assert calls == [("/models/m3", "/models/rr", "cpu")]
    assert info.backend == "local_seed"
    assert info.degraded is True  # 仍因未配置 Milvus 降级
    assert "未配置 MILVUS_URI" in info.fallback_reason
    assert "BGE 模型加载失败" not in info.fallback_reason
    assert info.embedding_backend == "bge-m3"
    assert info.reranker_backend == "bge-reranker-large"

    res = retriever.search("LangGraph 多步 Agent 工作流", top_k=3, rag_cfg={"cliff": {}})
    assert res.embedding_backend == "bge-m3"
    assert res.reranker_backend == "bge-reranker-large"
    assert "未配置 MILVUS_URI" in res.degraded_reason
    assert "BGE 重排失败" not in res.degraded_reason
    assert res.hits and res.hits[0]["rerank_mode"] == "bge-reranker-large"
    assert reranker.calls and embedder.query_texts


def test_milvus_ensure_collection_recreates_only_own_collection():
    fake = _FakeMilvus({"recruit_knowledge_v1": {"dim": 64}, "other_collection": {"dim": 64}})
    store = MilvusVectorStore(
        "http://milvus.test", collection="recruit_knowledge_v1", embedder=_FakeEmbedder(), client=fake.client()
    )
    assert store.dim == 1024
    store.ensure_collection()
    assert store.collection_action == "recreated"
    assert store.dim_before == 64
    assert store.dim_after == 1024
    assert fake.collections["recruit_knowledge_v1"]["dim"] == 1024
    assert fake.collections["other_collection"]["dim"] == 64
    drop_calls = [payload for path, payload in fake.calls if path == "/v2/vectordb/collections/drop"]
    assert drop_calls == [{"collectionName": "recruit_knowledge_v1"}]


def test_milvus_ensure_collection_created_and_reused_actions():
    empty = _FakeMilvus()
    store_created = MilvusVectorStore(
        "http://milvus.test", collection="recruit_knowledge_v1", embedder=_FakeEmbedder(), client=empty.client()
    )
    store_created.ensure_collection()
    assert store_created.collection_action == "created"
    assert store_created.dim_before is None
    assert store_created.dim_after == 1024
    assert empty.collections["recruit_knowledge_v1"]["dim"] == 1024

    existing = _FakeMilvus({"recruit_knowledge_v1": {"dim": 1024}})
    store_reused = MilvusVectorStore(
        "http://milvus.test", collection="recruit_knowledge_v1", embedder=_FakeEmbedder(), client=existing.client()
    )
    store_reused.ensure_collection()
    assert store_reused.collection_action == "reused"
    assert store_reused.dim_before == 1024
    assert store_reused.dim_after == 1024
    assert not [p for path, p in existing.calls if path == "/v2/vectordb/collections/drop"]

    # 维度无法解析时 fail-closed 抛 VectorStoreError，不盲目重建
    class _BrokenMilvus(_FakeMilvus):
        def handler(self, request):
            if request.url.path == "/v2/vectordb/collections/describe":
                return _json_resp({"code": 0, "data": {"fields": []}})
            return super().handler(request)

    broken = _BrokenMilvus({"recruit_knowledge_v1": {"dim": 64}})
    store_broken = MilvusVectorStore(
        "http://milvus.test", collection="recruit_knowledge_v1", embedder=_FakeEmbedder(), client=broken.client()
    )
    with pytest.raises(VectorStoreError, match="无法从 Milvus describe"):
        store_broken.ensure_collection()


def test_factory_with_bge_and_fake_milvus_end_to_end(monkeypatch):
    chunks = _chunks()
    fake = _FakeMilvus({"recruit_knowledge_v1": {"dim": 64}, "other_collection": {"dim": 64}})
    embedder = _FakeEmbedder()
    reranker = _FakeReranker(lambda q, t: 0.9 if "LangGraph" in t else 0.2)
    monkeypatch.setattr(knowledge, "load_bge_providers", lambda m3, rr, *, device="cpu": (embedder, reranker))
    retriever, info = build_knowledge_retriever(
        _settings(
            milvus_uri="http://milvus.test",
            bge_m3_model_path="/models/m3",
            bge_reranker_path="/models/rr",
        ),
        client=fake.client(),
    )
    assert info.backend == "milvus"
    assert info.fallback is False
    assert info.degraded is False
    assert info.fallback_reason == ""
    assert info.embedding_backend == "bge-m3"
    assert info.reranker_backend == "bge-reranker-large"
    assert info.indexed_count == len(chunks)

    own = fake.collections["recruit_knowledge_v1"]
    assert own["dim"] == 1024
    assert len(own["rows"]) == len(chunks)
    assert all(len(row["dense_vector"]) == 1024 for row in own["rows"].values())
    assert fake.collections["other_collection"]["dim"] == 64
    drop_calls = [payload for path, payload in fake.calls if path == "/v2/vectordb/collections/drop"]
    assert drop_calls == [{"collectionName": "recruit_knowledge_v1"}]

    search_payloads = [payload for path, payload in fake.calls if path == "/v2/vectordb/entities/search"]
    assert search_payloads == []  # 构建阶段尚未执行检索

    res = retriever.search("LangGraph 多步 Agent 工作流", top_k=3, rag_cfg={"cliff": {}})
    assert res.backend == "milvus"
    assert res.degraded is False
    assert res.degraded_reason == ""
    assert res.embedding_backend == "bge-m3"
    assert res.reranker_backend == "bge-reranker-large"
    assert res.hits and res.hits[0]["rerank_mode"] == "bge-reranker-large"
    assert "LangGraph" in res.hits[0]["text"]
    assert all(0.0 <= h["rerank_score"] <= 1.0 for h in res.hits)
    assert all(isinstance(h["dense_score"], float) for h in res.hits)

    search_payloads = [payload for path, payload in fake.calls if path == "/v2/vectordb/entities/search"]
    assert len(search_payloads) == 1
    assert len(search_payloads[0]["data"][0]) == 1024  # 查询向量必须 1024 维
    assert len(embedder.doc_batches) >= 1


def test_factory_mixed_batch_keeps_unchanged_rows_in_milvus(monkeypatch):
    chunks = _chunks()
    # 既有集合已是 1024 维并预置前 5 条种子（内容一致，应视为 unchanged 保留）
    existing_rows = {}
    for chunk in chunks[:5]:
        existing_rows[chunk.chunk_id] = {
            "chunk_id": chunk.chunk_id,
            "dense_vector": _fake_dim_vec(chunk.text, 1024),
            "text": chunk.text[:16000],
            "doc_type": chunk.doc_type,
            "status": chunk.status,
            "question_id": chunk.question_id,
            "job_family": chunk.job_family,
            "doc_json": json.dumps(chunk.to_dict(), ensure_ascii=False, sort_keys=True)[:16000],
        }
    fake = _FakeMilvus({"recruit_knowledge_v1": {"dim": 1024, "rows": existing_rows}})
    monkeypatch.setattr(
        knowledge,
        "load_bge_providers",
        lambda m3, rr, *, device="cpu": (_FakeEmbedder(), _FakeReranker()),
    )
    _, info = build_knowledge_retriever(
        _settings(
            milvus_uri="http://milvus.test",
            bge_m3_model_path="/models/m3",
            bge_reranker_path="/models/rr",
        ),
        client=fake.client(),
    )
    assert info.backend == "milvus"
    assert info.indexed_count == len(chunks)
    assert len(fake.collections["recruit_knowledge_v1"]["rows"]) == len(chunks)
    assert set(existing_rows).issubset(set(fake.collections["recruit_knowledge_v1"]["rows"]))
    delete_calls = [payload for path, payload in fake.calls if path == "/v2/vectordb/entities/delete"]
    assert delete_calls
    for cid in existing_rows:
        assert cid not in delete_calls[0]["filter"]  # 未变更行不得被删除
    assert not [p for path, p in fake.calls if path == "/v2/vectordb/collections/drop"]


# --------------------------------------------------------------------------- #
# 运行期降级：Milvus 失败保留 BGE；主检索的 BGE 重排降级向上传递
# --------------------------------------------------------------------------- #
def test_runtime_milvus_search_failure_keeps_bge_backends_and_reason():
    chunks = _chunks()
    embedder = _FakeEmbedder()
    reranker = _FakeReranker(lambda q, t: 0.7 if "LangGraph" in t else 0.1)

    class _BoomPrimary:
        def search(self, *args, **kwargs):
            raise RuntimeError("milvus down")

    local = LocalSeedVectorStore(chunks, embedder=embedder, reranker=reranker)
    info = VectorStoreInfo(
        backend="milvus",
        fallback=False,
        degraded=False,
        collection="recruit_knowledge_v1",
        indexed_count=local.indexed_count,
        embedding_backend="bge-m3",
        reranker_backend="bge-reranker-large",
    )
    retriever = KnowledgeRetriever(_BoomPrimary(), local, info, rag_cfg={"cliff": {}})
    res = retriever.search("LangGraph 多步 Agent 工作流", top_k=3)
    assert res.backend == "local_seed"
    assert res.degraded is True
    assert "Milvus 检索失败" in res.degraded_reason
    assert "RuntimeError" in res.degraded_reason
    assert res.embedding_backend == "bge-m3"
    assert res.reranker_backend == "bge-reranker-large"
    assert res.hits and res.hits[0]["rerank_mode"] == "bge-reranker-large"


def test_runtime_primary_rerank_degradation_propagates_to_retriever():
    class _Primary:
        def search(self, query, *, filters=None, top_k=10, rag_cfg=None):
            return RetrievalResult(
                query=query,
                hits=[{"chunk_id": "c1", "text": "x", "score": 0.5, "rerank_score": 0.5}],
                backend="milvus",
                degraded=True,
                degraded_reason="BGE 重排失败，降级为确定性公式重排: RagModelError: oom",
                cliff={"cutoff_at": 1, "kept": 1},
                filters=dict(filters or {}),
                embedding_backend="bge-m3",
                reranker_backend="hash",
            )

    local = LocalSeedVectorStore(_chunks())
    info = VectorStoreInfo(
        backend="milvus",
        fallback=False,
        degraded=False,
        collection="recruit_knowledge_v1",
        indexed_count=1,
        embedding_backend="bge-m3",
        reranker_backend="bge-reranker-large",
    )
    retriever = KnowledgeRetriever(_Primary(), local, info)
    res = retriever.search("LangGraph", top_k=3)
    assert res.backend == "milvus"
    assert res.degraded is True
    assert "BGE 重排失败" in res.degraded_reason
    assert res.embedding_backend == "bge-m3"
    assert res.reranker_backend == "hash"


def test_milvus_index_docs_empty_and_field_parse_helpers():
    store = MilvusVectorStore("http://milvus.test", collection="c1", embedder=_FakeEmbedder(), client=_FakeMilvus().client())
    assert store.index_docs([])["inserted"] == 0
    assert store._parse_search_ids({"records": []}) == []
    assert store._parse_search_ids([[{"chunk_id": "a", "distance": 0.9}, {"entity": {"chunk_id": "b"}}]]) == ["a", "b"]
    assert store._parse_search_rows([{"id": "x", "score": None}]) == [("x", None)]
