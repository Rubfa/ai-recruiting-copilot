"""M1 切片 C：RAG 检索与参考源测试（不联网；Milvus/面试鸭用 MockTransport/假对象）。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from app.services.knowledge import (
    normalize_job_family,
    CompositeReferenceSource,
    KnowledgeRetriever,
    LocalSeedVectorStore,
    MianshiyaSource,
    ReferenceItem,
    VectorStoreInfo,
    build_knowledge_retriever,
    build_reference_source,
    build_reference_query,
    load_seed_questions,
    reference_hits_for_question,
    seed_records_to_chunks,
)

pytestmark = [pytest.mark.m1_contract, pytest.mark.unit]


def _settings(**overrides):
    base = dict(
        milvus_uri=None,
        milvus_collection="recruit_knowledge_v1",
        mianshiya_enabled=False,
        mianshiya_timeout_seconds=2.0,
        mianshiya_max_results=5,
        mianshiya_base_url="https://example.invalid",
        config_dir=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_seed_bank_loads_and_validates():
    records = load_seed_questions()
    assert len(records) >= 10
    ids = [r.question_id for r in records]
    assert len(ids) == len(set(ids))
    qids = [r.question.id for r in records]
    assert len(qids) == len(set(qids))
    for rec in records:
        assert rec.question.question.strip()
        assert rec.status == "published"
        assert rec.source == "seed_bank"
        # fixture 完整性：每题必须声明非空且已规范化的岗位族，过滤契约测试才有可验证的种子数据
        families = rec.tags.get("job_family")
        assert isinstance(families, list) and families, f"种子题 {rec.question_id} 缺少非空 tags.job_family"
        assert all(isinstance(fam, str) and fam == normalize_job_family(fam) for fam in families), (
            f"种子题 {rec.question_id} 的 tags.job_family 存在空值或未规范化值: {families!r}"
        )


def test_local_seed_retriever_no_milvus_is_explicit_fallback():
    retriever, info = build_knowledge_retriever(_settings())
    assert info.backend == "local_seed"
    assert info.fallback is True
    assert info.degraded is True
    assert info.fallback_reason  # 必须显式说明原因
    assert info.indexed_count >= 10
    assert retriever.primary is None


def test_local_seed_search_returns_hybrid_rrf_cliff_result():
    retriever, info = build_knowledge_retriever(_settings())
    result = retriever.search("LangGraph RAG 多步 Agent 工作流", top_k=5)
    assert result.backend == "local_seed"
    assert result.degraded is True
    assert result.degraded_reason
    assert result.hits, "本地种子题库应能命中 LangGraph/RAG 相关题"
    top = result.hits[0]
    for key in ("chunk_id", "doc_id", "text", "score", "rrf_score", "question_id"):
        assert key in top or key in top.get("metadata", {})
    assert isinstance(result.cliff, dict)
    for key in ("cutoff_at", "reason", "rrf_k", "weights", "candidate_count", "kept"):
        assert key in result.cliff
    assert 1 <= len(result.hits) <= 5


def test_search_filters_by_job_family():
    # 先校验种子题 fixture 完整性：每题 tags.job_family 必须非空且为规范值，避免过滤断言建立在空集合上。
    seeds = load_seed_questions()
    assert len(seeds) >= 10
    seed_families: set[str] = set()
    checked_families = 0
    for rec in seeds:
        families = rec.tags.get("job_family")
        assert isinstance(families, list) and families, f"种子题 {rec.question_id} 缺少非空 tags.job_family"
        for fam in families:
            assert isinstance(fam, str) and fam, f"种子题 {rec.question_id} 含空岗位族"
            assert fam == normalize_job_family(fam), f"种子题 {rec.question_id} 含非规范岗位族: {fam!r}"
            seed_families.add(fam)
            checked_families += 1
    assert checked_families > 0
    # 下方过滤用到的两个岗位族必须真实存在于种子题库，防止过滤命中集合退化为空断言。
    assert {"ai-agent", "fusion-data"} <= seed_families, f"种子题库岗位族覆盖不足: {sorted(seed_families)}"

    retriever, _ = build_knowledge_retriever(_settings())
    # 种子题库 tags.job_family 规范口径为连字符形式（ai-agent / fusion-data / ai-fullstack）。
    result = retriever.search("Agent 工作流", filters={"job_family": "ai-agent"}, top_k=10)
    assert result.filters.get("job_family") == "ai-agent"
    assert result.hits
    for hit in result.hits:
        meta = hit.get("metadata") or {}
        family = meta.get("job_family", hit.get("job_family"))
        assert family in ("ai-agent", "")
        assert meta.get("tags", {}).get("job_family") is None or set(meta["tags"]["job_family"]) == {
            normalize_job_family(x) for x in meta["tags"]["job_family"]
        }

    # 过滤输入统一规范化：下划线写法 ai_agent 与规范连字符 ai-agent 等价，命中集合一致。
    underscored = retriever.search("Agent 工作流", filters={"job_family": "ai_agent"}, top_k=10)
    assert [h["chunk_id"] for h in underscored.hits] == [h["chunk_id"] for h in result.hits]
    assert underscored.filters.get("job_family") == "ai_agent"

    # 跨族排除：fusion-data 命中只能来自 fusion-data 族，且与 ai-agent 命中集合互不相交。
    fusion = retriever.search("Agent 工作流", filters={"job_family": "fusion-data"}, top_k=10)
    assert fusion.hits
    ai_ids = {h["chunk_id"] for h in result.hits}
    fusion_ids = {h["chunk_id"] for h in fusion.hits}
    assert ai_ids.isdisjoint(fusion_ids)
    for hit in fusion.hits:
        meta = hit.get("metadata") or {}
        assert meta.get("job_family", hit.get("job_family")) in ("fusion-data", "")


class _FailingPrimary:
    def search(self, *args, **kwargs):
        raise RuntimeError("milvus down: connection refused")


def test_runtime_milvus_failure_degrades_visibly_to_local():
    records = load_seed_questions()
    local = LocalSeedVectorStore(seed_records_to_chunks(records))
    info = VectorStoreInfo(
        backend="milvus", fallback=False, degraded=False, collection="c1", indexed_count=local.indexed_count
    )
    retriever = KnowledgeRetriever(_FailingPrimary(), local, info, rag_cfg={"weights": {"dense": 0.5, "sparse": 0.5}})
    result = retriever.search("Python 并发", top_k=5)
    assert result.backend == "local_seed"
    assert result.degraded is True
    assert "Milvus 检索失败" in result.degraded_reason
    assert "RuntimeError" in result.degraded_reason
    assert result.hits


def test_reference_source_disabled_mianshiya_only_local_bank():
    retriever, _ = build_knowledge_retriever(_settings())
    source, info = build_reference_source(_settings(mianshiya_enabled=False), retriever=retriever)
    assert info["mianshiya_enabled"] is False
    assert info["local_bank"] is True
    items = source.search("LangGraph RAG", limit=5)
    assert items
    assert all(isinstance(i, ReferenceItem) for i in items)
    assert all(i.source == "seed_bank" or i.source_question_id for i in items)
    dumped = [i.to_dict() for i in items]
    text = json.dumps(dumped, ensure_ascii=False)
    assert "reference_answer" not in text and "scoring_rubric" not in text


def _client_with(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_mianshiya_extracts_only_safe_fields_never_answer():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/question/search"
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": [
                    {
                        "questionId": "msy-1",
                        "title": "LangGraph 的状态机如何做中断恢复？",
                        "tags": ["LangGraph", "Agent"],
                        "difficulty": "中等",
                        "url": "https://example.invalid/q/msy-1",
                        "answer": "TOP_SECRET_ANSWER",
                        "solution": "TOP_SECRET_SOLUTION",
                    }
                ],
            },
        )

    src = MianshiyaSource("https://example.invalid", enabled=True, client=_client_with(handler), max_results=5)
    items = src.search("LangGraph 中断", limit=10)
    assert len(items) == 1
    item = items[0]
    assert item.source == "mianshiya"
    assert item.source_question_id == "msy-1"
    assert item.title.startswith("LangGraph")
    assert "TOP_SECRET_ANSWER" not in json.dumps(item.to_dict(), ensure_ascii=False)
    assert len(items) <= 5


def test_mianshiya_timeout_and_error_skipped_with_reason():
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    src = MianshiyaSource("https://example.invalid", enabled=True, timeout_seconds=0.5, client=_client_with(timeout_handler))
    assert src.search("LangGraph", limit=5) == []
    assert "超时" in src.last_error

    def err_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"message": "boom"})

    src2 = MianshiyaSource("https://example.invalid", enabled=True, client=_client_with(err_handler))
    assert src2.search("LangGraph", limit=5) == []
    assert "500" in src2.last_error


def test_mianshiya_disabled_does_not_call_network():
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - 被调用即失败
        raise AssertionError("disabled mianshiya 不应发起请求")

    src = MianshiyaSource("https://example.invalid", enabled=False, client=_client_with(handler))
    assert src.search("LangGraph", limit=5) == []


def test_reference_hits_for_question_returns_safe_dicts():
    hits = reference_hits_for_question(
        job={"title": "AI Agent 工程师", "domain": "人工智能", "must_have": ["LangGraph", "RAG"]},
        required_gaps=["d01"],
        gap_texts={"d01": "需要验证 LangGraph 实战"},
        settings=_settings(),
        limit=3,
    )
    assert 0 < len(hits) <= 3
    allowed = {"source", "source_question_id", "title", "tags", "difficulty", "source_question_url", "score"}
    for h in hits:
        assert set(h).issubset(allowed)
        assert h["source_question_id"]
        assert h["title"]


def test_reference_hits_failure_returns_empty_without_raising():
    class _Boom:
        def search(self, *args, **kwargs):
            raise RuntimeError("boom")

    hits = reference_hits_for_question(
        job={"title": "x"},
        settings=_settings(),
        source=CompositeReferenceSource(_Boom(), None),
    )
    assert hits == []


def test_build_reference_query_combines_job_and_gaps():
    q = build_reference_query(
        {"title": "AI Agent 工程师", "domain": "AI", "must_have": ["Python", "RAG"]},
        ["d01", "d03"],
        {"d01": "缺 LangGraph 经验"},
    )
    for token in ("AI Agent 工程师", "AI", "Python", "RAG", "d01", "d03", "缺 LangGraph 经验"):
        assert token in q
    assert build_reference_query(None) == ""
