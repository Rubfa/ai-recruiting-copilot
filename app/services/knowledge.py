"""切片 C：RAG 检索服务（Milvus REST 适配器 + 真实 BGE-M3/BGE-Reranker + 显式哈希降级 + 面试鸭可选参考源）。

口径（docs/MODULE_DESIGN.md Mod-03 / Mod-05 / Q5、docs/reviews/rag-embedding-audit-001.md）：
- 解析、结构化抽取、匹配评分**不得**经过 RAG；RAG 只服务出题参考（kb-search 共享检索）；
- 真实路径（``BGE_M3_MODEL_PATH`` + ``BGE_RERANKER_PATH`` 均配置且本机模型可用）：
  BGE-M3 生成 1024 维 L2 归一化稠密向量 + 稀疏 lexical_weights；BGE-Reranker-Large
  （sigmoid 0–1 分）对 RRF 融合候选重排；候选数超过断崖阈值时再走 ``cliff_cutoff``；
- Milvus 2.x standalone（REST API）只存稠密向量（1024 维）+ 标量字段与 doc_json；
  稀疏词法路在进程内由同一份 chunk 镜像计算（本适配器**不是** Milvus 服务端 hybrid 检索）；
  集合维度与当前嵌入维度不一致时仅 drop+recreate 本应用集合（``MILVUS_COLLECTION``）；
- 降级必须显式：未配置路径 / 路径不存在 / 权重缺失 / 设备不可用 / 加载失败 / 未配置 Milvus /
  Milvus 初始化或检索失败 → 日志与返回结果携带 ``degraded=True``、可读原因，并用
  ``embedding_backend``（``bge-m3`` 或 ``hash``）与 ``reranker_backend`` 区分真实与降级路径，
  绝不静默把哈希 64 维路径冒充 BGE-M3；
- 种子题库（``config/seed_questions.yaml``）必须带 source / version / status，且入库前通过
  与生成题同一套 ``validate_question_set`` 校验；检索只返回 status=published；
- 面试鸭参考源：默认关闭（``MIANSHIYA_ENABLED=false``）；启用后只取标题/标签/难度/链接，
  绝不读取或存储题解正文；超时 2 秒、最多 5 条、失败跳过并记录原因，不阻塞出题。
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import math
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
import time
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol, Sequence

import httpx
import yaml

from app.core.redaction import redact_text
from app.domain.enums import QuestionSetStatus
from app.domain.models import JobSpec, Question, QuestionSet
from app.services.rag_models import (
    BGE_M3_BACKEND,
    BGE_M3_DIM,
    BGE_RERANKER_BACKEND,
    HASH_BACKEND,
    HASH_FALLBACK_DIM,
    load_bge_providers,
)
from app.services.retrieval import cliff_cutoff, rrf_merge
from app.services.validators import validate_question_set

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SEED_PATH = REPO_ROOT / "config" / "seed_questions.yaml"
DEFAULT_COLLECTION = "recruit_knowledge_v1"
# 哈希降级路径维度（旧口径）；真实 BGE-M3 路径维度见 BGE_M3_DIM=1024
EMBEDDING_DIM = HASH_FALLBACK_DIM
DEFAULT_RRF_MAX_RESULTS = 10
DEFAULT_TOP_K = 10
_MISSING = object()
# 种子题库 source 的统一规范标识（入库/测试/文档一致口径）
SEED_SOURCE = "seed_bank"

# --------------------------------------------------------------------------- #
# D-RAG-04：并发保护辅助（LocalSeedVectorStore / MilvusVectorStore 读写加 RLocks）
# --------------------------------------------------------------------------- #
def _synchronized(method):  # noqa: ANN001, ANN201 - 通用锁装饰器，保留原签名语义
    """用实例的 ``_lock``（RLock）串行化方法读写，避免镜像/字典并发修改异常。"""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


# --------------------------------------------------------------------------- #
# D-RAG-03：运行期 RAG 状态事实缓存（/api/health 只读，绝不触发模型加载/重建）
# --------------------------------------------------------------------------- #
_STATUS_LOCK = threading.Lock()
_LAST_RAG_STATUS: dict[str, Any] = {}
_UNINITIALIZED_RAG_REASON = (
    "知识库检索器尚未构建，按显式降级口径展示（embedding_backend=hash，reranker_backend=hash）"
)


def _utc_now() -> str:
    """当前 UTC 时间 ISO 字符串（状态事实时间戳）。"""
    return datetime.now(timezone.utc).isoformat()


def _default_rag_status() -> dict[str, Any]:
    """从未构建检索器时的安全默认 RAG 状态（显式降级口径，不冒充 BGE/Milvus）。"""
    return {
        "built": False,
        "backend": "local_seed",
        "fallback": True,
        "degraded": True,
        "degraded_reason": _UNINITIALIZED_RAG_REASON,
        "fallback_reason": _UNINITIALIZED_RAG_REASON,
        "collection": DEFAULT_COLLECTION,
        "indexed_count": 0,
        "mianshiya_enabled": False,
        "embedding_backend": HASH_BACKEND,
        "reranker_backend": HASH_BACKEND,
    }


def _status_from_info(info: VectorStoreInfo, *, extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """把 VectorStoreInfo 转成可序列化的 RAG 状态事实（含 degraded 原因与双 backend）。"""
    status: dict[str, Any] = {
        "built": True,
        "backend": info.backend,
        "fallback": bool(info.fallback),
        "degraded": bool(info.degraded),
        "degraded_reason": str(info.fallback_reason or ""),
        "fallback_reason": str(info.fallback_reason or ""),
        "collection": info.collection,
        "indexed_count": int(info.indexed_count),
        "mianshiya_enabled": bool(info.mianshiya_enabled),
        "embedding_backend": info.embedding_backend,
        "reranker_backend": info.reranker_backend,
    }
    if extra:
        status.update(dict(extra))
    status["updated_at"] = _utc_now()
    return status


def record_rag_status(status: Mapping[str, Any]) -> dict[str, Any]:
    """更新进程内最近一次 RAG 状态事实（加锁拷贝，供 /api/health 与题集/报告透传）。"""
    snapshot = dict(status)
    snapshot.setdefault("updated_at", _utc_now())
    with _STATUS_LOCK:
        _LAST_RAG_STATUS.clear()
        _LAST_RAG_STATUS.update(snapshot)
    return snapshot


def get_last_rag_status() -> dict[str, Any]:
    """返回最近一次 RAG 状态快照的拷贝；从未构建时返回显式降级默认值（不读取/加载模型）。"""
    with _STATUS_LOCK:
        if not _LAST_RAG_STATUS:
            return {**_default_rag_status(), "updated_at": ""}
        return dict(_LAST_RAG_STATUS)


def reset_last_rag_status() -> None:
    """清空进程内 RAG 状态（测试隔离用）。"""
    with _STATUS_LOCK:
        _LAST_RAG_STATUS.clear()


def normalize_job_family(value: Any) -> str:
    """规范化岗位族标识：去首尾空白、转小写、空白与下划线统一为连字符（ai_agent → ai-agent）。"""
    return re.sub(r"[\s_]+", "-", str(value or "").strip().lower()).strip("-")


class KnowledgeError(RuntimeError):
    """知识库检索基础错误。"""


class SeedBankError(KnowledgeError):
    """种子题库非法或未通过统一 validator（fail-closed）。"""


class VectorStoreError(KnowledgeError):
    """向量库适配器不可用或返回非法响应（调用方需显式降级）。"""


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SeedQuestionRecord:
    """种子题库单条记录（带来源、版本、状态与统一校验后的题目模型）。"""

    question_id: str
    question: Question
    reference_answer: str
    scoring_rubric: dict[str, str]
    difficulty: str
    category: str
    tags: dict[str, Any]
    source: str
    source_question_url: str
    status: str
    version: int
    job_family: str = ""

    def to_question(self) -> Question:
        return self.question.model_copy(deep=True)


@dataclass(frozen=True)
class ChunkRecord:
    """可检索 chunk（chunk_id 为幂等主键）。"""

    chunk_id: str
    doc_id: str
    doc_type: str
    source_id: str
    text: str
    status: str = "published"
    question_id: str = ""
    job_family: str = ""
    version: int = 1
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "doc_id": self.doc_id,
            "doc_type": self.doc_type,
            "source_id": self.source_id,
            "text": self.text,
            "status": self.status,
            "question_id": self.question_id,
            "job_family": self.job_family,
            "version": self.version,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class VectorStoreInfo:
    """检索后端选择事实（谁在用、是否降级、原因）。"""

    backend: str
    fallback: bool
    degraded: bool
    fallback_reason: str = ""
    collection: str = ""
    indexed_count: int = 0
    mianshiya_enabled: bool = False
    # 嵌入/重排后端事实：真实模型为 bge-m3 / bge-reranker-large，降级为 hash（绝不混称）
    embedding_backend: str = HASH_BACKEND
    reranker_backend: str = HASH_BACKEND

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "fallback": self.fallback,
            "degraded": self.degraded,
            "fallback_reason": self.fallback_reason,
            "collection": self.collection,
            "indexed_count": self.indexed_count,
            "mianshiya_enabled": self.mianshiya_enabled,
            "embedding_backend": self.embedding_backend,
            "reranker_backend": self.reranker_backend,
        }


@dataclass(frozen=True)
class ReferenceItem:
    """出题参考条目（只含标题/标签/难度/链接等安全字段，题库参考另带 source 标识）。"""

    source: str
    source_question_id: str
    title: str
    tags: tuple[str, ...] = ()
    difficulty: str = ""
    url: str = ""
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "source_question_id": self.source_question_id,
            "title": self.title,
            "tags": list(self.tags),
            "difficulty": self.difficulty,
            "source_question_url": self.url,
            "score": round(float(self.score), 6),
        }


@dataclass(frozen=True)
class RetrievalResult:
    """一次检索的完整结果（含融合、断崖与降级事实）。"""

    query: str
    hits: list[dict[str, Any]] = field(default_factory=list)
    backend: str = "local"
    degraded: bool = False
    degraded_reason: str = ""
    cliff: dict[str, Any] = field(default_factory=dict)
    filters: dict[str, Any] = field(default_factory=dict)
    # 本次检索实际使用的嵌入/重排后端（bge-m3 / bge-reranker-large / hash）
    embedding_backend: str = HASH_BACKEND
    reranker_backend: str = HASH_BACKEND

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "hits": self.hits,
            "backend": self.backend,
            "degraded": self.degraded,
            "degraded_reason": self.degraded_reason,
            "cliff": self.cliff,
            "filters": self.filters,
            "embedding_backend": self.embedding_backend,
            "reranker_backend": self.reranker_backend,
        }


# --------------------------------------------------------------------------- #
# 种子题库加载 + 统一 validator
# --------------------------------------------------------------------------- #
def seed_path_default() -> Path:
    return DEFAULT_SEED_PATH


def _load_yaml_mapping(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SeedBankError(f"读取种子题库失败 {path}: {exc}") from exc
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise SeedBankError(f"种子题库 YAML 解析失败 {path}: {redact_text(str(exc))}") from exc
    if not isinstance(data, dict):
        raise SeedBankError(f"种子题库顶层必须是 mapping: {path}")
    return data


def _seed_job_spec(records: Sequence[SeedQuestionRecord]) -> JobSpec:
    """由种子题引用构造校验用岗位（must_have 取全部引用并集）。"""
    must_have: list[str] = []
    for rec in records:
        for ref in rec.question.must_have_refs:
            if ref not in must_have:
                must_have.append(ref)
    if not must_have:
        must_have = ["通用能力"]
    return JobSpec(job_id="seed-bank", title="种子题库校验岗位", must_have=must_have)


def load_seed_questions(
    path: str | Path | None = None,
    *,
    questions_cfg: Mapping[str, Any] | None = None,
) -> list[SeedQuestionRecord]:
    """加载并严格校验种子题库；任何字段缺失/非法/重复或 validator 不通过都抛 SeedBankError。"""
    seed_path = Path(path) if path is not None else DEFAULT_SEED_PATH
    data = _load_yaml_mapping(seed_path)
    items = data.get("questions")
    if not isinstance(items, list) or not items:
        raise SeedBankError(f"种子题库缺少非空 questions 列表: {seed_path}")

    cfg: dict[str, Any]
    if questions_cfg is None:
        from app.core.config import load_config

        cfg = dict(load_config().questions)
    else:
        cfg = dict(questions_cfg)

    records: list[SeedQuestionRecord] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise SeedBankError(f"种子题第 {idx} 条必须是对象")
        qid = str(item.get("question_id") or "").strip()
        if not qid:
            raise SeedBankError(f"种子题第 {idx} 条缺少 question_id")
        if qid in seen_ids:
            raise SeedBankError(f"种子题 question_id 重复: {qid}")
        seen_ids.add(qid)
        status = str(item.get("status") or "").strip()
        if status not in ("draft", "published", "retired"):
            raise SeedBankError(f"种子题 {qid} status 非法: {status!r}（只允许 draft/published/retired）")
        source = str(item.get("source") or "").strip()
        if not source:
            raise SeedBankError(f"种子题 {qid} 缺少 source")
        version = item.get("version")
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise SeedBankError(f"种子题 {qid} version 必须为正整数")
        question_text = item.get("question")
        if not isinstance(question_text, str) or not question_text.strip():
            raise SeedBankError(f"种子题 {qid} question 为空")
        rubric = item.get("scoring_rubric")
        if not isinstance(rubric, dict) or not all(
            isinstance(rubric.get(k), str) and rubric.get(k, "").strip()
            for k in ("excellent", "pass", "fail")
        ):
            raise SeedBankError(f"种子题 {qid} scoring_rubric 必须含非空 excellent/pass/fail")
        reference_answer = item.get("reference_answer")
        if not isinstance(reference_answer, str) or not reference_answer.strip():
            raise SeedBankError(f"种子题 {qid} reference_answer 为空")
        tags = item.get("tags")
        if not isinstance(tags, dict):
            raise SeedBankError(f"种子题 {qid} tags 必须是对象")
        job_families = tags.get("job_family") or []
        if isinstance(job_families, str):
            job_families = [job_families]
        if not isinstance(job_families, list):
            raise SeedBankError(f"种子题 {qid} tags.job_family 必须是数组")
        # 统一规范化岗位族标识（下划线/空白→连字符、小写），保证种子题、过滤输入与命中元数据同口径。
        job_families = [normalize_job_family(x) for x in job_families if normalize_job_family(x)]
        tags = {**dict(tags), "job_family": list(job_families)}
        try:
            question = Question.model_validate(
                {
                    "id": qid,
                    "question": question_text,
                    "category": item.get("category"),
                    "why_this_candidate": item.get("why_this_candidate", ""),
                    "assess_points": item.get("assess_points", []),
                    "difficulty": item.get("difficulty"),
                    "anchors": item.get("anchors"),
                    "follow_ups": item.get("follow_ups", []),
                    "reference_answer_outline": reference_answer,
                    "must_have_refs": item.get("must_have_refs", []),
                    "target_gaps": item.get("target_gaps", []),
                    "resume_refs": item.get("resume_refs", []),
                    "evidence_refs": item.get("evidence_refs", []),
                    "source_question_id": str(item.get("source_question_id") or qid),
                    "source_question_url": str(item.get("source_question_url") or ""),
                }
            )
        except Exception as exc:  # noqa: BLE001 - Pydantic 校验错误统一转 SeedBankError
            raise SeedBankError(f"种子题 {qid} 字段不合法: {redact_text(str(exc))}") from exc
        records.append(
            SeedQuestionRecord(
                question_id=qid,
                question=question,
                reference_answer=reference_answer,
                scoring_rubric=dict(rubric),
                difficulty=str(item.get("difficulty") or ""),
                category=str(item.get("category") or ""),
                tags=dict(tags),
                source=source,
                source_question_url=str(item.get("source_question_url") or ""),
                status=status,
                version=int(version),
                job_family=str(job_families[0]) if job_families else "",
            )
        )

    # 与生成题同一套 validator：用种子全集（仅 published）构造题单做确定性校验
    published = [r for r in records if r.status == "published"]
    if published:
        job = _seed_job_spec(published)
        qset = QuestionSet(
            id="seed-bank",
            job_id=job.job_id,
            version=1,
            # 种子题库仅复用题单 validator 校验，不是面试中锁定的题单，状态用 draft
            status=QuestionSetStatus.DRAFT,
            questions=[r.question for r in published],
            coverage_json={
                "must_have": {m: [] for m in job.must_have},
                "gaps": {},
            },
            config_snapshot={"source": "seed_questions.yaml"},
        )
        known = {e for r in published for e in r.question.evidence_refs}
        result = validate_question_set(qset, job, cfg, required_gaps=[], known_evidence_ids=known)
        if not result.passed:
            raise SeedBankError("种子题库未通过统一题单 validator: " + "；".join(result.errors))
    return records


def seed_records_to_chunks(records: Sequence[SeedQuestionRecord]) -> list[ChunkRecord]:
    """种子题 → 检索 chunk（仅含题面、考察点、参考答案要点与标签；不含 PII）。"""
    chunks: list[ChunkRecord] = []
    for rec in records:
        q = rec.question
        parts = [
            q.question,
            "考察点：" + "；".join(q.assess_points),
            "参考答案要点：" + rec.reference_answer,
            "标签：" + "、".join(str(t) for t in (rec.tags.get("skills") or [])),
        ]
        text = "\n".join(p for p in parts if p.strip())
        chunks.append(
            ChunkRecord(
                chunk_id=f"seed:{rec.question_id}",
                doc_id=f"doc:{rec.question_id}",
                doc_type="question",
                source_id=rec.source,
                text=text,
                status=rec.status,
                question_id=rec.question_id,
                job_family=rec.job_family,
                version=rec.version,
                metadata={
                    "title": q.question,
                    "tags": rec.tags,
                    "difficulty": rec.difficulty,
                    "category": rec.category,
                    "source_question_id": rec.question_id,
                    "source_question_url": rec.source_question_url,
                    "must_have_refs": list(q.must_have_refs),
                },
            )
        )
    return chunks


# --------------------------------------------------------------------------- #
# 确定性嵌入 / 稀疏词法（零外部模型依赖，用于本地回退与候选重排）
# --------------------------------------------------------------------------- #
_WORD_RE = re.compile(r"[a-z0-9][a-z0-9_+#.\-]*", re.IGNORECASE)


def _tokens(text: str) -> list[str]:
    """轻量 token 化：英文/数字词 + CJK 单字与二元组（不依赖分词模型）。"""
    lowered = text.lower()
    toks = _WORD_RE.findall(lowered)
    cjk = [ch for ch in lowered if "\u4e00" <= ch <= "\u9fff"]
    toks.extend(cjk)
    toks.extend(cjk[i] + cjk[i + 1] for i in range(len(cjk) - 1))
    return toks


def dense_embed(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """哈希投影的确定性稠密向量（L2 归一化；仅本地适配器使用，不冒充 BGE-M3）。"""
    vec = [0.0] * dim
    for tok in _tokens(text):
        digest = hashlib.md5(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 8) for v in vec]


def sparse_weights(text: str) -> dict[str, float]:
    """稀疏词法权重（词频 L2 归一化）。"""
    counts: dict[str, float] = {}
    for tok in _tokens(text):
        counts[tok] = counts.get(tok, 0.0) + 1.0
    norm = math.sqrt(sum(v * v for v in counts.values())) or 1.0
    return {k: round(v / norm, 8) for k, v in counts.items()}


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        return 0.0
    return float(sum(x * y for x, y in zip(a, b)))


def sparse_dot(a: Mapping[str, float], b: Mapping[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return float(sum(v * b.get(k, 0.0) for k, v in a.items()))


def _lexical_overlap(query: str, text: str) -> float:
    """查询与文档的确定性词法重合率（0–1），作为重排特征。"""
    qa = set(_tokens(query))
    tb = set(_tokens(text))
    if not qa or not tb:
        return 0.0
    return len(qa & tb) / len(qa)


# --------------------------------------------------------------------------- #
# 过滤与融合（本地与 Milvus 共用）
# --------------------------------------------------------------------------- #
def _filter_values(value: Any) -> set[str]:
    if isinstance(value, (list, tuple, set, frozenset)):
        return {str(v) for v in value if str(v)}
    return {str(value)}


def matches_filters(chunk: ChunkRecord, filters: Mapping[str, Any] | None) -> bool:
    """pre-filter：question 文档默认只允许 status=published；支持 doc_type/status/job_family/skills。"""
    filters = filters or {}
    if chunk.doc_type == "question" and chunk.status != "published":
        return False
    for key, val in filters.items():
        if val is None or val == "" or val == []:
            continue
        allowed = _filter_values(val)
        if key == "doc_type":
            if chunk.doc_type not in allowed:
                return False
        elif key == "status":
            if chunk.status not in allowed:
                return False
        elif key == "question_id":
            if chunk.question_id not in allowed:
                return False
        elif key == "job_family":
            # 岗位族为软过滤：记录未标注 job_family 也保留，避免误伤跨族题；
            # 比较前双方统一规范化（ai_agent 与 ai-agent 等价），其它族明确排除。
            chunk_family = normalize_job_family(chunk.job_family)
            allowed_families = {normalize_job_family(v) for v in allowed}
            if chunk_family and chunk_family not in allowed_families:
                return False
        elif key == "skills":
            tags = chunk.metadata.get("tags") or {}
            skills = tags.get("skills") if isinstance(tags, dict) else None
            have = {str(s) for s in (skills or [])}
            if have and not (have & allowed):
                return False
        else:
            meta_val = chunk.metadata.get(key)
            if meta_val is None or str(meta_val) not in allowed:
                return False
    return True


def _rag_params(rag_cfg: Mapping[str, Any] | None) -> tuple[dict[str, float], int, dict[str, Any]]:
    cfg = dict(rag_cfg or {})
    weights_raw = cfg.get("weights") or {}
    dense_w = float(weights_raw.get("dense", 0.5))
    sparse_w = float(weights_raw.get("sparse", 0.5))
    if dense_w < 0 or sparse_w < 0 or dense_w + sparse_w <= 0:
        raise KnowledgeError("rag.weights 非法：需非负且合计 > 0")
    rrf_k = int(cfg.get("rrf_k", 60))
    cliff_cfg = dict(cfg.get("cliff") or {})
    return {"dense": dense_w, "sparse": sparse_w}, rrf_k, cliff_cfg


def _encode_docs(
    embedder: Any | None, texts: Sequence[str]
) -> tuple[list[list[float]], list[dict[str, float]]]:
    """批量编码文档：有真实嵌入提供方走其 embed_documents，否则走哈希 64 维降级路径。"""
    if embedder is not None:
        dens, spars = embedder.embed_documents(list(texts))
        return [list(d) for d in dens], [dict(s) for s in spars]
    return [dense_embed(t) for t in texts], [sparse_weights(t) for t in texts]


def _encode_query(embedder: Any | None, text: str) -> tuple[list[float], dict[str, float]]:
    """编码查询：有真实嵌入提供方走其 embed_query，否则走哈希 64 维降级路径。"""
    if embedder is not None:
        dense, sparse = embedder.embed_query(text)
        return list(dense), dict(sparse)
    return dense_embed(text), sparse_weights(text)


def _fuse_rankings(
    *,
    query: str,
    dense_ranked: list[dict[str, Any]],
    sparse_ranked: list[dict[str, Any]],
    rag_cfg: Mapping[str, Any] | None,
    max_results: int = DEFAULT_RRF_MAX_RESULTS,
    reranker: Any | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    """加权 RRF 融合 → 重排（真实 BGE-Reranker-Large 0–1 分；失败/缺失显式降级公式）→ 断崖截断。

    返回 ``(kept, meta, rerank_degraded_reason)``；rerank_degraded_reason 非空表示真实重排不可用或
    调用失败，本次已显式降级为确定性公式 ``0.85*rrf_norm + 0.15*lexical_overlap`` 并需向上暴露。
    """
    weights, rrf_k, cliff_cfg = _rag_params(rag_cfg)
    merged = rrf_merge(
        [dense_ranked, sparse_ranked],
        [weights["dense"], weights["sparse"]],
        rrf_k=rrf_k,
        max_results=max_results,
        id_key="chunk_id",
    )
    max_rrf = (weights["dense"] + weights["sparse"]) / (rrf_k + 1)
    rerank_reason = ""
    rerank_scores: list[float] = []
    used_rerank_backend = HASH_BACKEND
    if reranker is not None and merged:
        try:
            raw_scores = [float(s) for s in reranker.score(query, [str(item.get("text", "")) for item in merged])]
            if len(raw_scores) != len(merged):
                raise KnowledgeError(f"重排分数数量不匹配: 期望 {len(merged)}，实际 {len(raw_scores)}")
            rerank_scores = [min(1.0, max(0.0, s)) for s in raw_scores]
            used_rerank_backend = str(getattr(reranker, "backend", BGE_RERANKER_BACKEND))
        except Exception as exc:  # noqa: BLE001 - 运行期重排失败必须显式降级并暴露原因
            rerank_reason = (
                f"BGE 重排失败，降级为确定性公式重排: {type(exc).__name__}: {redact_text(str(exc))[:160]}"
            )
            rerank_scores = []
    for idx, item in enumerate(merged):
        norm = float(item.get("rrf_score", 0.0)) / max_rrf if max_rrf > 0 else 0.0
        item["dense_score"] = round(float(item.get("dense_score", 0.0)), 6)
        item["sparse_score"] = round(float(item.get("sparse_score", 0.0)), 6)
        if rerank_scores:
            item["rerank_score"] = round(rerank_scores[idx], 6)
            item["rerank_mode"] = used_rerank_backend
        else:
            lex = _lexical_overlap(query, str(item.get("text", "")))
            item["rerank_score"] = round(0.85 * norm + 0.15 * lex, 6)
            item["rerank_mode"] = "formula"
        item["score"] = item["rerank_score"]
    # 真实重排分已具备 0–1 语义，按重排分降序重排（同分保持 RRF 原序以保证确定性）；
    # 公式降级路径保持 RRF 融合顺序（其分值单调依赖于 RRF 排序）。
    if rerank_scores:
        order = sorted(range(len(merged)), key=lambda i: (-merged[i]["rerank_score"], i))
        merged = [merged[i] for i in order]
    cliff = cliff_cutoff(merged, cliff_cfg)
    meta = {
        "cutoff_at": cliff.cutoff_at,
        "reason": cliff.reason,
        "rrf_k": rrf_k,
        "weights": weights,
        "candidate_count": len(merged),
        "kept": len(cliff.kept),
        "rerank_backend": used_rerank_backend,
    }
    return cliff.kept, meta, rerank_reason


# --------------------------------------------------------------------------- #
# 本地种子适配器（显式回退，不冒充 Milvus/BGE-M3）
# --------------------------------------------------------------------------- #
class LocalSeedVectorStore:
    """本地种子题库适配器：真实嵌入/重排（可选注入）+ 稀疏词法 + RRF + 断崖；默认哈希 64 维降级。"""

    backend = "local_seed"

    def __init__(
        self,
        chunks: Iterable[ChunkRecord] | None = None,
        *,
        embedder: Any | None = None,
        reranker: Any | None = None,
    ) -> None:
        # embedder/reranker 为空表示显式降级路径（哈希 64 维 + 公式重排）
        self.embedder = embedder
        self.reranker = reranker
        self.dim = int(getattr(embedder, "dim", EMBEDDING_DIM)) if embedder is not None else EMBEDDING_DIM
        self.embedding_backend = (
            str(getattr(embedder, "backend", BGE_M3_BACKEND)) if embedder is not None else HASH_BACKEND
        )
        self.reranker_backend = (
            str(getattr(reranker, "backend", BGE_RERANKER_BACKEND)) if reranker is not None else HASH_BACKEND
        )
        # D-RAG-04：读写并发保护（RLock 可重入，search→_search_impl 嵌套安全）
        self._lock = threading.RLock()
        self._chunks: dict[str, ChunkRecord] = {}
        self._dense: dict[str, list[float]] = {}
        self._sparse: dict[str, dict[str, float]] = {}
        self._indexed_versions: dict[str, int] = {}
        if chunks is not None:
            self.index_docs(list(chunks))

    @property
    @_synchronized
    def indexed_count(self) -> int:
        return len(self._chunks)

    @_synchronized
    def index_docs(self, chunks: Iterable[ChunkRecord]) -> dict[str, Any]:
        """幂等 upsert：同 chunk_id 且内容/版本一致则不重复写；新/变更项批量编码后写入。"""
        inserted = 0
        updated = 0
        unchanged = 0
        pending: list[ChunkRecord] = []
        for chunk in chunks:
            prev = self._chunks.get(chunk.chunk_id)
            if prev is not None and prev == chunk:
                unchanged += 1
                continue
            if prev is None:
                inserted += 1
            else:
                updated += 1
            pending.append(chunk)
        if pending:
            dens, spars = _encode_docs(self.embedder, [c.text for c in pending])
            for chunk, dense, sparse in zip(pending, dens, spars):
                self._chunks[chunk.chunk_id] = chunk
                self._dense[chunk.chunk_id] = dense
                self._sparse[chunk.chunk_id] = sparse
                self._indexed_versions[chunk.chunk_id] = chunk.version
        return {
            "backend": self.backend,
            "inserted": inserted,
            "updated": updated,
            "unchanged": unchanged,
            "total": len(self._chunks),
        }

    def index_seed_bank(
        self,
        path: str | Path | None = None,
        *,
        records: Sequence[SeedQuestionRecord] | None = None,
    ) -> dict[str, Any]:
        recs = list(records) if records is not None else load_seed_questions(path)
        return self.index_docs(seed_records_to_chunks(recs))

    @_synchronized
    def search(
        self,
        query: str,
        *,
        filters: Mapping[str, Any] | None = None,
        top_k: int = DEFAULT_TOP_K,
        rag_cfg: Mapping[str, Any] | None = None,
        degraded_reason: str | None = None,
        backend: str | None = None,
    ) -> RetrievalResult:
        if degraded_reason is None:
            degraded_reason = (
                "使用本地种子适配器（未启用 Milvus；嵌入/重排为真实 BGE 模型）"
                if self.embedder is not None
                else "使用本地种子适配器（哈希 64 维降级路径，非 BGE-M3/Milvus 等价能力）"
            )
        return self._search_impl(
            query,
            filters=filters,
            top_k=top_k,
            rag_cfg=rag_cfg,
            degraded_reason=degraded_reason,
            backend=backend or self.backend,
        )

    @_synchronized
    def _search_impl(
        self,
        query: str,
        *,
        filters: Mapping[str, Any] | None,
        top_k: int,
        rag_cfg: Mapping[str, Any] | None,
        degraded_reason: str,
        backend: str,
        extra_dense: list[dict[str, Any]] | None = None,
    ) -> RetrievalResult:
        if not query or not query.strip():
            raise KnowledgeError("检索 query 不能为空")
        top_k = max(1, int(top_k))
        candidate_ids = [cid for cid, chunk in self._chunks.items() if matches_filters(chunk, filters)]
        # D-RAG-02：运行期查询编码失败（异常/空稠密向量/稀疏异常）→ 显式降级哈希 64 维，不抛错
        query_fallback_reason = ""
        query_backend = self.embedding_backend
        try:
            q_dense, q_sparse = _encode_query(self.embedder, query)
            if self.embedder is not None and (
                not isinstance(q_dense, (list, tuple)) or len(q_dense) == 0
            ):
                raise KnowledgeError("BGE 查询编码返回空稠密向量")
        except Exception as exc:  # noqa: BLE001 - 查询编码降级需兜底
            query_fallback_reason = (
                "BGE 查询编码失败，降级哈希 64 维检索（embedding_backend=hash，非 BGE-M3）: "
                f"{type(exc).__name__}: {redact_text(str(exc))[:200]}"
            )
            logger.warning("kb-search query_encode_degraded=true reason=%s", query_fallback_reason)
            q_dense, q_sparse = dense_embed(query), sparse_weights(query)
            query_backend = HASH_BACKEND

        dense_ranked: list[dict[str, Any]] = []
        if extra_dense:
            dense_ranked = [dict(d) for d in extra_dense if d.get("chunk_id") in set(candidate_ids)]
        if not dense_ranked:
            scored: list[tuple[float, str]] = []
            for cid in candidate_ids:
                scored.append((cosine(q_dense, self._dense[cid]), cid))
            scored.sort(key=lambda t: (-t[0], t[1]))
            dense_ranked = [
                {**self._chunks[cid].to_dict(), "dense_score": score}
                for score, cid in scored
            ]

        sparse_scored: list[tuple[float, str]] = []
        for cid in candidate_ids:
            sparse_scored.append((sparse_dot(q_sparse, self._sparse[cid]), cid))
        sparse_scored.sort(key=lambda t: (-t[0], t[1]))
        sparse_by_id: dict[str, float] = {cid: score for score, cid in sparse_scored}
        sparse_ranked: list[dict[str, Any]] = []
        for score, cid in sparse_scored:
            if score <= 0:
                continue
            sparse_ranked.append({**self._chunks[cid].to_dict(), "sparse_score": score})

        # 稠密候选缺失的 chunk 用本地稀疏分补齐（用于融合展示）
        seen_dense = {d["chunk_id"] for d in dense_ranked}
        for cid in candidate_ids:
            if cid not in seen_dense:
                dense_ranked.append({**self._chunks[cid].to_dict(), "dense_score": 0.0})
        for item in dense_ranked:
            item["sparse_score"] = sparse_by_id.get(item["chunk_id"], 0.0)

        max_results = max(top_k * 2, DEFAULT_RRF_MAX_RESULTS)
        # D-RAG-02：查询编码已降级哈希 64 维时，重排路也一并不再使用真实重排器，
        # 返回 embedding_backend=hash、reranker_backend=hash 的“双 hash”显式降级结果。
        active_reranker = None if query_fallback_reason else self.reranker
        kept, cliff_meta, rerank_reason = _fuse_rankings(
            query=query,
            dense_ranked=dense_ranked,
            sparse_ranked=sparse_ranked,
            rag_cfg=rag_cfg,
            max_results=max_results,
            reranker=active_reranker,
        )
        # 降级原因合并：向量库/Milvus 降级、查询编码降级 与 BGE 重排降级都要如实暴露
        effective_reason = "；".join(
            p for p in (degraded_reason, query_fallback_reason, rerank_reason) if p
        )
        used_reranker_backend = (
            self.reranker_backend
            if not rerank_reason and not query_fallback_reason
            else HASH_BACKEND
        )
        hits = kept[:top_k]
        return RetrievalResult(
            query=query,
            hits=hits,
            backend=backend,
            degraded=effective_reason != "",
            degraded_reason=effective_reason,
            cliff=cliff_meta,
            filters=dict(filters or {}),
            embedding_backend=query_backend,
            reranker_backend=used_reranker_backend,
        )


# --------------------------------------------------------------------------- #
# Milvus 2.4.x REST 适配器（稠密 ANN + pre-filter；稀疏词法由本地镜像计算）
# --------------------------------------------------------------------------- #
class MilvusVectorStore:
    """Milvus 2.x REST v2 适配器（httpx；无需 pymilvus；已在 2.6.7 实测）。

    说明（诚实口径）：
    - 本适配器通过 Milvus REST API 做集合管理与稠密 ANN 检索（pre-filter 下推）；
    - 稀疏词法路在进程内对同一批 chunk 镜像计算，随后与稠密路做加权 RRF + 断崖；
      这样在 M1 Spike 时间盒内避免引入 pymilvus / sparse 索引配置的重依赖；
    - 任何 HTTP/协议/集合错误都抛 ``VectorStoreError``（带状态码与响应片段），由上层显式降级。
    """

    backend = "milvus"

    def __init__(
        self,
        uri: str,
        *,
        collection: str = DEFAULT_COLLECTION,
        dim: int | None = None,
        embedder: Any | None = None,
        reranker: Any | None = None,
        timeout: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not uri or not uri.strip():
            raise VectorStoreError("MilvusVectorStore 需要非空 MILVUS_URI")
        self.uri = uri.rstrip("/")
        self.collection = collection
        # dim 未显式指定时跟随嵌入提供方（BGE-M3=1024；哈希降级=64），避免 schema 与向量维度错配
        if dim is not None:
            self.dim = int(dim)
        elif embedder is not None:
            self.dim = int(getattr(embedder, "dim", EMBEDDING_DIM))
        else:
            self.dim = EMBEDDING_DIM
        self.embedder = embedder
        self.reranker = reranker
        self.embedding_backend = (
            str(getattr(embedder, "backend", BGE_M3_BACKEND)) if embedder is not None else HASH_BACKEND
        )
        self.reranker_backend = (
            str(getattr(reranker, "backend", BGE_RERANKER_BACKEND)) if reranker is not None else HASH_BACKEND
        )
        # 集合生命周期事实（供状态汇报/真实 smoke 证据：created|reused|recreated 与维度变化）
        self.collection_action = ""
        self.dim_before: int | None = None
        self.dim_after: int | None = None
        self._collection_ready = False
        # D-RAG-04：集合初始化/镜像读写/检索并发保护（RLock 可重入，index_docs→ensure_collection 安全）
        self._lock = threading.RLock()
        self._client = client or httpx.Client(base_url=self.uri, timeout=timeout)
        self._owns_client = client is None
        self._mirror: dict[str, ChunkRecord] = {}
        self._mirror_dense: dict[str, list[float]] = {}
        self._mirror_sparse: dict[str, dict[str, float]] = {}

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    # ---- 底层 REST 调用 ----
    def _post(self, path: str, payload: dict[str, Any]) -> Any:
        try:
            resp = self._client.post(path, json=payload)
        except httpx.HTTPError as exc:
            raise VectorStoreError(f"Milvus 请求失败 {path}: {type(exc).__name__}: {redact_text(str(exc))}") from exc
        if resp.status_code >= 400:
            raise VectorStoreError(
                f"Milvus HTTP {resp.status_code} {path}: {redact_text(resp.text[:200])}"
            )
        try:
            body = resp.json()
        except ValueError as exc:
            raise VectorStoreError(f"Milvus 响应非 JSON {path}: {redact_text(resp.text[:200])}") from exc
        if isinstance(body, dict) and int(body.get("code", 0) or 0) != 0:
            raise VectorStoreError(
                f"Milvus 返回错误 code={body.get('code')} message={redact_text(str(body.get('message', ''))[:200])}"
            )
        return body.get("data") if isinstance(body, dict) else body

    def health(self) -> bool:
        self._post("/v2/vectordb/collections/list", {})
        return True

    def has_collection(self) -> bool:
        data = self._post("/v2/vectordb/collections/has", {"collectionName": self.collection})
        if isinstance(data, dict):
            return bool(data.get("has"))
        return bool(data)

    def _describe_dim(self) -> int:
        """调用 Milvus describe 解析 dense_vector 字段维度；解析失败抛 VectorStoreError（fail-closed）。"""
        data = self._post("/v2/vectordb/collections/describe", {"collectionName": self.collection})
        fields = data.get("fields") if isinstance(data, dict) else None
        if not isinstance(fields, list):
            raise VectorStoreError(f"Milvus describe 响应缺少 fields: collection={self.collection}")
        for item in fields:
            if not isinstance(item, dict) or item.get("name") != "dense_vector":
                continue
            params = item.get("params") or item.get("elementTypeParams") or []
            if isinstance(params, dict):
                raw = params.get("dim")
                if raw is not None:
                    return int(raw)
            elif isinstance(params, list):
                for entry in params:
                    if isinstance(entry, dict) and entry.get("key") == "dim":
                        return int(entry.get("value"))
            if item.get("dim") is not None:
                return int(item["dim"])
        raise VectorStoreError(
            f"无法从 Milvus describe 响应解析 dense_vector 维度: collection={self.collection}"
        )

    @_synchronized
    def ensure_collection(self) -> None:
        """确保本应用集合存在且 dense_vector 维度与当前嵌入维度一致；维度不符仅重建本集合。"""
        if self._collection_ready:
            return
        if self.has_collection():
            existing_dim = self._describe_dim()
            self.dim_before = existing_dim
            if existing_dim == self.dim:
                self.collection_action = "reused"
                self.dim_after = self.dim
                self._collection_ready = True
                logger.info(
                    "Milvus 集合可复用 collection=%s dim=%s", self.collection, self.dim
                )
                return
            # 仅允许 drop 本应用配置的集合（MILVUS_COLLECTION），绝不触碰其它集合
            logger.warning(
                "Milvus 集合维度不匹配，自动 drop 并重建本应用集合 collection=%s existing_dim=%s expected_dim=%s",
                self.collection,
                existing_dim,
                self.dim,
            )
            self._post("/v2/vectordb/collections/drop", {"collectionName": self.collection})
            self._mirror.clear()
            self._mirror_dense.clear()
            self._mirror_sparse.clear()
            self.collection_action = "recreated"
        else:
            self.dim_before = None
            self.collection_action = "created"
        payload = {
            "collectionName": self.collection,
            "schema": {
                "autoID": False,
                "enableDynamicField": True,
                "fields": [
                    {
                        "fieldName": "chunk_id",
                        "dataType": "VarChar",
                        "isPrimary": True,
                        "elementTypeParams": {"max_length": 128},
                    },
                    {
                        "fieldName": "dense_vector",
                        "dataType": "FloatVector",
                        "elementTypeParams": {"dim": self.dim},
                    },
                    {"fieldName": "text", "dataType": "VarChar", "elementTypeParams": {"max_length": 16384}},
                    {"fieldName": "doc_type", "dataType": "VarChar", "elementTypeParams": {"max_length": 32}},
                    {"fieldName": "status", "dataType": "VarChar", "elementTypeParams": {"max_length": 16}},
                    {"fieldName": "question_id", "dataType": "VarChar", "elementTypeParams": {"max_length": 128}},
                    {"fieldName": "job_family", "dataType": "VarChar", "elementTypeParams": {"max_length": 64}},
                    {"fieldName": "doc_json", "dataType": "VarChar", "elementTypeParams": {"max_length": 16384}},
                ],
            },
            "indexParams": [
                {
                    "metricType": "COSINE",
                    "fieldName": "dense_vector",
                    "indexName": "dense_idx",
                    "indexType": "AUTOINDEX",
                }
            ],
        }
        self._post("/v2/vectordb/collections/create", payload)
        self.dim_after = self.dim
        self._collection_ready = True
        logger.info(
            "Milvus 集合已创建 collection=%s dim=%s action=%s", self.collection, self.dim, self.collection_action
        )

    def _row_of(self, chunk: ChunkRecord, dense_vector: Sequence[float] | None = None) -> dict[str, Any]:
        vector = list(dense_vector) if dense_vector is not None else _encode_docs(self.embedder, [chunk.text])[0][0]
        return {
            "chunk_id": chunk.chunk_id,
            "dense_vector": vector,
            "text": chunk.text[:16000],
            "doc_type": chunk.doc_type,
            "status": chunk.status,
            "question_id": chunk.question_id,
            "job_family": chunk.job_family,
            "doc_json": json.dumps(chunk.to_dict(), ensure_ascii=False, sort_keys=True)[:16000],
        }

    def _parse_row(self, raw: Mapping[str, Any]) -> ChunkRecord:
        if "doc_json" in raw and isinstance(raw.get("doc_json"), str):
            try:
                obj = json.loads(raw["doc_json"])
                if isinstance(obj, dict) and obj.get("chunk_id"):
                    return ChunkRecord(
                        chunk_id=str(obj["chunk_id"]),
                        doc_id=str(obj.get("doc_id", "")),
                        doc_type=str(obj.get("doc_type", "")),
                        source_id=str(obj.get("source_id", "")),
                        text=str(obj.get("text", "")),
                        status=str(obj.get("status", "")),
                        question_id=str(obj.get("question_id", "")),
                        job_family=str(obj.get("job_family", "")),
                        version=int(obj.get("version", 1)),
                        metadata=dict(obj.get("metadata") or {}),
                    )
            except (ValueError, TypeError):
                pass
        return ChunkRecord(
            chunk_id=str(raw.get("chunk_id", "")),
            doc_id=str(raw.get("doc_id", "")),
            doc_type=str(raw.get("doc_type", "")),
            source_id=str(raw.get("source_id", "")),
            text=str(raw.get("text", "")),
            status=str(raw.get("status", "")),
            question_id=str(raw.get("question_id", "")),
            job_family=str(raw.get("job_family", "")),
            version=int(raw.get("version", 1)),
            metadata=dict(raw.get("metadata") or {}),
        )

    @_synchronized
    def load_mirror(self) -> int:
        """从 Milvus 拉取全部 chunk 到本地镜像，用于稀疏词法路与结果字段补全。"""
        data = self._post(
            "/v2/vectordb/entities/query",
            {
                "collectionName": self.collection,
                "filter": 'doc_type in ["question","knowledge","jd"]',
                "outputFields": ["chunk_id", "doc_json"],
                "limit": 1000,
            },
        )
        rows = data if isinstance(data, list) else (data or {}).get("records", []) if isinstance(data, dict) else []
        mirror: dict[str, ChunkRecord] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            chunk = self._parse_row(row)
            if chunk.chunk_id:
                mirror[chunk.chunk_id] = chunk
        self._mirror = mirror
        if mirror:
            mirror_chunks = list(mirror.values())
            dens, spars = _encode_docs(self.embedder, [c.text for c in mirror_chunks])
            self._mirror_dense = {c.chunk_id: d for c, d in zip(mirror_chunks, dens)}
            self._mirror_sparse = {c.chunk_id: s for c, s in zip(mirror_chunks, spars)}
        else:
            self._mirror_dense = {}
            self._mirror_sparse = {}
        return len(mirror)

    def _parse_search_rows(self, data: Any) -> list[tuple[str, float | None]]:
        """解析 Milvus search 响应为 (chunk_id, 原始距离/分) 列表（兼容多种嵌套形态）。"""
        rows: list[Any]
        if isinstance(data, list) and data and isinstance(data[0], list):
            rows = data[0]
        elif isinstance(data, list):
            rows = data
        else:
            rows = []
        parsed: list[tuple[str, float | None]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            cid = row.get("chunk_id") or (row.get("entity") or {}).get("chunk_id") or row.get("id")
            if not cid:
                continue
            raw_dist = row.get("distance", row.get("score"))
            dist: float | None
            try:
                dist = float(raw_dist) if raw_dist is not None else None
            except (TypeError, ValueError):
                dist = None
            parsed.append((str(cid), dist))
        return parsed

    def _parse_search_ids(self, data: Any) -> list[str]:
        return [cid for cid, _ in self._parse_search_rows(data)]

    @_synchronized
    def index_docs(self, chunks: Iterable[ChunkRecord]) -> dict[str, Any]:
        """幂等 upsert：仅对本批中新增/变更的 chunk_id 先删后插（不删除未变更行）。"""
        items = list(chunks)
        if not items:
            return {"backend": self.backend, "inserted": 0, "updated": 0, "unchanged": 0, "total": len(self._mirror)}
        if not self._collection_ready:
            self.ensure_collection()
        unchanged = 0
        new_items: list[ChunkRecord] = []
        for chunk in items:
            prev = self._mirror.get(chunk.chunk_id)
            if prev is not None and prev == chunk:
                unchanged += 1
                continue
            new_items.append(chunk)
        if not new_items:
            return {"backend": self.backend, "inserted": 0, "updated": 0, "unchanged": unchanged, "total": len(self._mirror)}
        # 只删除待写入的 chunk_id；未变更行不在 delete filter 内，避免混合批次误删既有数据
        ids = [c.chunk_id for c in new_items]
        filter_expr = "chunk_id in [" + ",".join(json.dumps(i, ensure_ascii=False) for i in ids) + "]"
        self._post("/v2/vectordb/entities/delete", {"collectionName": self.collection, "filter": filter_expr})
        dens, spars = _encode_docs(self.embedder, [c.text for c in new_items])
        rows = [self._row_of(c, dense_vector=d) for c, d in zip(new_items, dens)]
        self._post("/v2/vectordb/entities/insert", {"collectionName": self.collection, "data": rows})
        # Milvus 默认 Bounded 一致性：写入后短时间内 query/search 可能尚不可见，等待新行可见再返回
        self._wait_visible(ids)
        inserted = len(new_items)
        for chunk, dense, sparse in zip(new_items, dens, spars):
            self._mirror[chunk.chunk_id] = chunk
            self._mirror_dense[chunk.chunk_id] = dense
            self._mirror_sparse[chunk.chunk_id] = sparse
        return {
            "backend": self.backend,
            "inserted": inserted,
            "updated": 0,
            "unchanged": unchanged,
            "total": len(self._mirror),
        }

    def _wait_visible(self, ids: Sequence[str], *, timeout: float = 5.0) -> bool:
        """等待新写入的 chunk_id 在 Milvus 查询中可见，避免紧随其后的 load_mirror 读到空集合。"""
        expected = set(ids)
        if not expected:
            return True
        filter_expr = "chunk_id in [" + ",".join(json.dumps(i, ensure_ascii=False) for i in ids) + "]"
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            try:
                data = self._post(
                    "/v2/vectordb/entities/query",
                    {
                        "collectionName": self.collection,
                        "filter": filter_expr,
                        "outputFields": ["chunk_id"],
                        "limit": max(1, len(ids)),
                    },
                )
            except VectorStoreError:
                data = []
            rows = data if isinstance(data, list) else (data or {}).get("records", []) if isinstance(data, dict) else []
            seen = {str(row.get("chunk_id")) for row in rows if isinstance(row, dict)}
            if expected <= seen:
                return True
            if time.monotonic() >= deadline:
                logger.warning(
                    "Milvus 写入后等待可见超时 collection=%s expected=%s visible=%s",
                    self.collection,
                    len(expected),
                    len(expected & seen),
                )
                return False
            time.sleep(0.1)

    def index_seed_bank(
        self,
        path: str | Path | None = None,
        *,
        records: Sequence[SeedQuestionRecord] | None = None,
    ) -> dict[str, Any]:
        recs = list(records) if records is not None else load_seed_questions(path)
        return self.index_docs(seed_records_to_chunks(recs))

    def _build_filter_expr(self, filters: Mapping[str, Any] | None) -> str:
        clauses: list[str] = []
        filters = filters or {}
        if filters.get("doc_type"):
            vals = ", ".join(json.dumps(v, ensure_ascii=False) for v in sorted(_filter_values(filters["doc_type"])))
            clauses.append(f"doc_type in [{vals}]")
        if filters.get("status"):
            vals = ", ".join(json.dumps(v, ensure_ascii=False) for v in sorted(_filter_values(filters["status"])))
            clauses.append(f"status in [{vals}]")
        else:
            # question 文档只允许 published：其余文档类型不受限
            clauses.append('(doc_type != "question" or status == "published")')
        if filters.get("question_id"):
            vals = ", ".join(json.dumps(v, ensure_ascii=False) for v in sorted(_filter_values(filters["question_id"])))
            clauses.append(f"question_id in [{vals}]")
        if filters.get("job_family"):
            vals = ", ".join(
                json.dumps(normalize_job_family(v), ensure_ascii=False)
                for v in sorted({normalize_job_family(x) for x in _filter_values(filters["job_family"])})
            )
            clauses.append(f'(job_family == "" or job_family in [{vals}])')
        return " and ".join(clauses) or 'chunk_id != ""'

    @_synchronized
    def search(
        self,
        query: str,
        *,
        filters: Mapping[str, Any] | None = None,
        top_k: int = DEFAULT_TOP_K,
        rag_cfg: Mapping[str, Any] | None = None,
    ) -> RetrievalResult:
        if not query or not query.strip():
            raise KnowledgeError("检索 query 不能为空")
        top_k = max(1, int(top_k))
        expr = self._build_filter_expr(filters)
        # D-RAG-02：Milvus 查询编码失败时不向 Milvus 发 64 维错配请求，直接交给本地镜像显式降级路径
        try:
            q_dense, q_sparse = _encode_query(self.embedder, query)
            if self.embedder is not None and (
                not isinstance(q_dense, (list, tuple)) or len(q_dense) == 0
            ):
                raise KnowledgeError("BGE 查询编码返回空稠密向量")
        except Exception as exc:  # noqa: BLE001 - 查询编码降级需兜底
            logger.warning(
                "kb-search milvus query_encode_degraded=true reason=%s: %s",
                type(exc).__name__,
                redact_text(str(exc))[:200],
            )
            q_dense, q_sparse = dense_embed(query), sparse_weights(query)
            data = None
        else:
            data = self._post(
                "/v2/vectordb/entities/search",
                {
                    "collectionName": self.collection,
                    "data": [q_dense],
                    "annsField": "dense_vector",
                    "limit": max(top_k * 3, 20),
                    "filter": expr,
                    "outputFields": ["chunk_id", "doc_json"],
                },
            )
        dense_rows = self._parse_search_rows(data)
        # 稀疏路：本地镜像按同一 filter 过滤后打分（镜像缺失时显式告警，不伪造结果）
        candidate_ids = [cid for cid, chunk in self._mirror.items() if matches_filters(chunk, filters)]
        sparse_scored = sorted(
            ((sparse_dot(q_sparse, self._mirror_sparse[cid]), cid) for cid in candidate_ids),
            key=lambda t: (-t[0], t[1]),
        )
        dense_seen: set[str] = set()
        dense_ranked: list[dict[str, Any]] = []
        for rank, (cid, distance) in enumerate(dense_rows):
            if cid in dense_seen or cid not in self._mirror:
                continue
            dense_seen.add(cid)
            # 优先使用 Milvus 返回的真实距离/相似度；响应缺失该字段时退回倒数排名并保留排序语义
            dense_score = distance if distance is not None else 1.0 / (rank + 1)
            dense_ranked.append({**self._mirror[cid].to_dict(), "dense_score": round(float(dense_score), 6)})
        sparse_ranked = [
            {**self._mirror[cid].to_dict(), "sparse_score": round(score, 6)}
            for score, cid in sparse_scored
            if score > 0
        ]
        local_view = LocalSeedVectorStore(embedder=self.embedder, reranker=self.reranker)
        local_view._chunks = dict(self._mirror)
        local_view._dense = dict(self._mirror_dense)
        local_view._sparse = dict(self._mirror_sparse)
        return local_view._search_impl(
            query,
            filters=filters,
            top_k=top_k,
            rag_cfg=rag_cfg,
            degraded_reason="",
            backend="milvus",
            extra_dense=dense_ranked,
        )


# --------------------------------------------------------------------------- #
# 检索服务（运行期显式降级）+ 构建工厂
# --------------------------------------------------------------------------- #
class KnowledgeRetriever:
    """运行期检索入口：优先主适配器；运行期失败时显式回退本地并标记 degraded。"""

    def __init__(
        self,
        primary: Any,
        local: LocalSeedVectorStore,
        info: VectorStoreInfo,
        *,
        rag_cfg: Mapping[str, Any] | None = None,
    ) -> None:
        self.primary = primary
        self.local = local
        self.info = info
        self.rag_cfg = dict(rag_cfg or {})

    def _record_runtime_status(self, result: RetrievalResult) -> None:
        """D-RAG-03：把本次运行期检索的真实后端/降级事实写入进程内最近状态（health 只读展示）。"""
        status = _status_from_info(self.info)
        degraded = bool(self.info.degraded or result.degraded)
        reason = result.degraded_reason or (self.info.fallback_reason if degraded else "")
        status.update(
            {
                "backend": result.backend,
                "fallback": result.backend != "milvus",
                "degraded": degraded,
                "degraded_reason": reason,
                "fallback_reason": reason,
                "embedding_backend": result.embedding_backend or status["embedding_backend"],
                "reranker_backend": result.reranker_backend or status["reranker_backend"],
                "query": result.query,
                "hit_count": len(result.hits),
            }
        )
        record_rag_status(status)

    def search(
        self,
        query: str,
        *,
        filters: Mapping[str, Any] | None = None,
        top_k: int = DEFAULT_TOP_K,
        rag_cfg: Mapping[str, Any] | None = None,
    ) -> RetrievalResult:
        cfg = rag_cfg if rag_cfg is not None else self.rag_cfg
        if self.primary is not None and not self.info.fallback:
            try:
                result = self.primary.search(query, filters=filters, top_k=top_k, rag_cfg=cfg)
                # 保留主检索结果的后端事实（含 BGE 重排运行期降级时 primary 给出的 degraded 状态）
                merged = RetrievalResult(
                    query=result.query,
                    hits=result.hits,
                    backend="milvus",
                    degraded=bool(self.info.degraded or result.degraded),
                    degraded_reason=result.degraded_reason or self.info.fallback_reason,
                    cliff=result.cliff,
                    filters=result.filters,
                    embedding_backend=result.embedding_backend or self.info.embedding_backend,
                    reranker_backend=result.reranker_backend or self.info.reranker_backend,
                )
                self._record_runtime_status(merged)
                return merged
            except Exception as exc:  # noqa: BLE001 - 运行期降级必须可见且不阻断主线
                reason = f"Milvus 检索失败，回退本地种子适配器: {type(exc).__name__}: {redact_text(str(exc))[:200]}"
                logger.warning("kb-search degraded=true reason=%s", reason)
                # RetrievalResult 为冻结结构，降级原因通过 local.search 入参一次性写入，不再二次赋值。
                fallback_result = self.local.search(
                    query, filters=filters, top_k=top_k, rag_cfg=cfg, degraded_reason=reason, backend="local_seed"
                )
                self._record_runtime_status(fallback_result)
                return fallback_result
        reason = self.info.fallback_reason or "主向量库未启用，使用本地种子适配器（显式降级）"
        logger.warning("kb-search degraded=true backend=local_seed reason=%s", reason)
        local_result = self.local.search(
            query, filters=filters, top_k=top_k, rag_cfg=cfg, degraded_reason=reason, backend="local_seed"
        )
        self._record_runtime_status(local_result)
        return local_result

    def index_seed_bank(
        self,
        path: str | Path | None = None,
        *,
        records: Sequence[SeedQuestionRecord] | None = None,
    ) -> dict[str, Any]:
        recs = list(records) if records is not None else load_seed_questions(path)
        local_stats = self.local.index_docs(seed_records_to_chunks(recs))
        if self.primary is not None and not self.info.fallback:
            try:
                stats = self.primary.index_seed_bank(path, records=recs)
                stats["fallback"] = False
                stats["degraded"] = False
                record_rag_status(
                    _status_from_info(self.info, extra={"indexed_count": int(stats.get("total", 0))})
                )
                return stats
            except Exception as exc:  # noqa: BLE001 - 索引失败显式回退并记录
                reason = f"Milvus 索引失败，回退本地种子适配器: {type(exc).__name__}: {redact_text(str(exc))[:200]}"
                logger.warning("kb-search index degraded=true reason=%s", reason)
                self.info = VectorStoreInfo(
                    backend="local_seed",
                    fallback=True,
                    degraded=True,
                    fallback_reason=reason,
                    collection=self.info.collection,
                    indexed_count=local_stats.get("total", 0),
                    mianshiya_enabled=self.info.mianshiya_enabled,
                    embedding_backend=self.info.embedding_backend,
                    reranker_backend=self.info.reranker_backend,
                )
                record_rag_status(
                    _status_from_info(self.info, extra={"indexed_count": int(local_stats.get("total", 0))})
                )
                result = dict(local_stats)
                result.update({"fallback": True, "degraded": True, "fallback_reason": reason})
                return result
        result = dict(local_stats)
        result.update(
            {
                "fallback": True,
                "degraded": True,
                "fallback_reason": self.info.fallback_reason,
                "backend": "local_seed",
                "total": self.local.indexed_count,
            }
        )
        record_rag_status(
            _status_from_info(self.info, extra={"indexed_count": self.local.indexed_count})
        )
        return result


def _load_rag_cfg(settings: Any | None = None) -> dict[str, Any]:
    try:
        from app.core.config import load_config

        cfg_root = getattr(settings, "config_dir", None) if settings is not None else None
        bundle = load_config(cfg_root)
        rag = bundle.settings.get("rag") if isinstance(bundle.settings, dict) else None
        return dict(rag) if isinstance(rag, dict) else {}
    except Exception as exc:  # noqa: BLE001 - 配置加载失败退回保底参数并记录
        logger.warning("加载 rag 配置失败，使用保底参数: %s", redact_text(str(exc)))
        return {"weights": {"dense": 0.5, "sparse": 0.5}, "rrf_k": 60, "cliff": {}}


def _resolve_model_providers(
    settings: Any,
) -> tuple[Any | None, Any | None, str, str, int, str]:
    """按环境配置解析 BGE-M3 嵌入与 BGE-Reranker-Large 重排提供方。

    返回 ``(embedder, reranker, embedding_backend, reranker_backend, dim, degraded_reason)``；
    任一条件不满足（路径缺失/不存在/权重缺失/设备不可用/加载失败）都显式降级到哈希 64 维路径，
    并返回可读原因，绝不静默冒充 BGE-M3。
    """
    m3_path = str(getattr(settings, "bge_m3_model_path", None) or "").strip()
    rr_path = str(getattr(settings, "bge_reranker_path", None) or "").strip()
    device = str(getattr(settings, "embedding_device", None) or "cpu").strip().lower() or "cpu"
    if not m3_path and not rr_path:
        reason = (
            "未配置 BGE_M3_MODEL_PATH / BGE_RERANKER_PATH，显式降级哈希 64 维检索"
            "（embedding_backend=hash，reranker_backend=hash，非 BGE-M3）"
        )
        return None, None, HASH_BACKEND, HASH_BACKEND, EMBEDDING_DIM, reason
    missing = [
        name
        for name, value in (("BGE_M3_MODEL_PATH", m3_path), ("BGE_RERANKER_PATH", rr_path))
        if not value
    ]
    if missing:
        reason = (
            f"缺少 {' / '.join(missing)}（真实路径需同时配置 BGE_M3_MODEL_PATH 与 BGE_RERANKER_PATH），"
            "显式降级哈希 64 维检索（embedding_backend=hash，reranker_backend=hash，非 BGE-M3）"
        )
        return None, None, HASH_BACKEND, HASH_BACKEND, EMBEDDING_DIM, reason
    try:
        embedder, reranker = load_bge_providers(m3_path, rr_path, device=device)
        dim = int(getattr(embedder, "dim", BGE_M3_DIM))
        if dim != BGE_M3_DIM:
            raise KnowledgeError(f"BGE-M3 嵌入维度异常: 期望 {BGE_M3_DIM}，实际 {dim}")
        emb_backend = str(getattr(embedder, "backend", BGE_M3_BACKEND))
        rr_backend = str(getattr(reranker, "backend", BGE_RERANKER_BACKEND))
        return embedder, reranker, emb_backend, rr_backend, dim, ""
    except Exception as exc:  # noqa: BLE001 - 模型加载失败必须显式降级并暴露原因
        reason = (
            f"BGE 模型加载失败，显式降级哈希 64 维检索（embedding_backend=hash，reranker_backend=hash，"
            f"非 BGE-M3）: {type(exc).__name__}: {redact_text(str(exc))[:200]}"
        )
        logger.warning("kb-search bge_load_failed degraded=true reason=%s", reason)
        return None, None, HASH_BACKEND, HASH_BACKEND, EMBEDDING_DIM, reason


def build_knowledge_retriever(
    settings: Any | None = None,
    *,
    seed_path: str | Path | None = None,
    rag_cfg: Mapping[str, Any] | None = None,
    client: httpx.Client | None = None,
    records: Sequence[SeedQuestionRecord] | None = None,
) -> tuple[KnowledgeRetriever, VectorStoreInfo]:
    """构建检索服务：解析 BGE 模型（失败显式降级哈希），配置了 MILVUS_URI 则尝试 Milvus，否则本地种子适配器。"""
    if settings is None:
        from app.core.settings import load_settings

        settings = load_settings()
    cfg = dict(rag_cfg) if rag_cfg is not None else _load_rag_cfg(settings)
    recs = list(records) if records is not None else load_seed_questions(seed_path)
    embedder, reranker, emb_backend, rr_backend, _dim, model_reason = _resolve_model_providers(settings)
    # D-RAG-02：文档编码失败（如 sparse_linear.pt/colbert_linear.pt 缺失、编码异常）→ 显式降级本地种子哈希 64 维
    doc_encode_failed = False
    try:
        local = LocalSeedVectorStore(seed_records_to_chunks(recs), embedder=embedder, reranker=reranker)
    except Exception as exc:  # noqa: BLE001 - 文档编码失败必须显式降级
        doc_encode_failed = True
        doc_reason = (
            "BGE 文档编码失败，降级哈希 64 维（embedding_backend=hash，reranker_backend=hash，非 BGE-M3）: "
            f"{type(exc).__name__}: {redact_text(str(exc))[:200]}"
        )
        logger.warning("kb-search bge_doc_encode_failed degraded=true reason=%s", doc_reason)
        model_reason = f"{model_reason}；{doc_reason}" if model_reason else doc_reason
        embedder = None
        reranker = None
        emb_backend = HASH_BACKEND
        rr_backend = HASH_BACKEND
        local = LocalSeedVectorStore(seed_records_to_chunks(recs))
    milvus_uri = getattr(settings, "milvus_uri", None)
    collection = getattr(settings, "milvus_collection", DEFAULT_COLLECTION) or DEFAULT_COLLECTION
    mianshiya_enabled = bool(getattr(settings, "mianshiya_enabled", False))

    if not milvus_uri or doc_encode_failed:
        if doc_encode_failed:
            base_reason = "BGE 文档编码失败，跳过 Milvus 并回退本地种子适配器（显式降级，能力非等价）"
        else:
            base_reason = "未配置 MILVUS_URI，使用本地种子适配器（显式降级，能力非等价）"
        reason = f"{base_reason}；{model_reason}" if model_reason else base_reason
        logger.warning("kb-search backend=local_seed fallback=true degraded=true reason=%s", reason)
        info = VectorStoreInfo(
            backend="local_seed",
            fallback=True,
            degraded=True,
            fallback_reason=reason,
            collection=collection,
            indexed_count=local.indexed_count,
            mianshiya_enabled=mianshiya_enabled,
            embedding_backend=emb_backend,
            reranker_backend=rr_backend,
        )
        record_rag_status(_status_from_info(info))
        return KnowledgeRetriever(None, local, info, rag_cfg=cfg), info

    try:
        primary = MilvusVectorStore(
            milvus_uri, collection=collection, embedder=embedder, reranker=reranker, client=client
        )
        primary.health()
        primary.ensure_collection()
        primary.load_mirror()
        primary.index_seed_bank(seed_path, records=recs)
        primary.load_mirror()
        logger.info(
            "kb-search backend=milvus fallback=false degraded=%s collection=%s indexed=%s "
            "embedding_backend=%s reranker_backend=%s collection_action=%s dim_before=%s dim_after=%s",
            bool(model_reason),
            collection,
            len(primary._mirror),  # noqa: SLF001 - 读取适配器镜像计数用于状态汇报
            emb_backend,
            rr_backend,
            primary.collection_action,
            primary.dim_before,
            primary.dim_after,
        )
        info = VectorStoreInfo(
            backend="milvus",
            fallback=False,
            degraded=bool(model_reason),
            fallback_reason=model_reason,
            collection=collection,
            indexed_count=len(primary._mirror),  # noqa: SLF001
            mianshiya_enabled=mianshiya_enabled,
            embedding_backend=emb_backend,
            reranker_backend=rr_backend,
        )
        record_rag_status(
            _status_from_info(
                info,
                extra={"collection_action": primary.collection_action},
            )
        )
        return KnowledgeRetriever(primary, local, info, rag_cfg=cfg), info
    except Exception as exc:  # noqa: BLE001 - 初始化失败必须显式回退并记录原因
        base_reason = f"Milvus 初始化失败，回退本地种子适配器: {type(exc).__name__}: {redact_text(str(exc))[:200]}"
        reason = f"{base_reason}；{model_reason}" if model_reason else base_reason
        logger.warning("kb-search backend=local_seed fallback=true degraded=true reason=%s", reason)
        info = VectorStoreInfo(
            backend="local_seed",
            fallback=True,
            degraded=True,
            fallback_reason=reason,
            collection=collection,
            indexed_count=local.indexed_count,
            mianshiya_enabled=mianshiya_enabled,
            embedding_backend=emb_backend,
            reranker_backend=rr_backend,
        )
        record_rag_status(_status_from_info(info))
        return KnowledgeRetriever(None, local, info, rag_cfg=cfg), info


# --------------------------------------------------------------------------- #
# 出题参考源：本地题库（默认）+ 面试鸭（可选，默认关闭，只取标题/标签/难度/链接）
# --------------------------------------------------------------------------- #
class QuestionReferenceSource(Protocol):
    def search(self, query: str, *, limit: int = 5) -> list[ReferenceItem]: ...


class LocalBankReferenceSource:
    """本地已入库（status=published）题目的参考方向（来自检索服务 hits）。"""

    def __init__(self, retriever: KnowledgeRetriever) -> None:
        self.retriever = retriever
        # D-RAG-03：保留最近一次检索结果的后端/降级事实，供出题链与 /api/health 透传
        self.last_result: RetrievalResult | None = None

    def search(self, query: str, *, limit: int = 5) -> list[ReferenceItem]:
        result = self.retriever.search(
            query,
            filters={"doc_type": "question", "status": "published"},
            top_k=max(1, min(int(limit), 5)),
        )
        self.last_result = result
        items: list[ReferenceItem] = []
        for hit in result.hits:
            meta = dict(hit.get("metadata") or {})
            title = str(meta.get("title") or hit.get("text", "").splitlines()[0][:200])
            tags_obj = meta.get("tags") or {}
            raw_tags = tags_obj.get("skills") if isinstance(tags_obj, dict) else []
            items.append(
                ReferenceItem(
                    source="seed_bank",
                    source_question_id=str(hit.get("question_id") or ""),
                    title=title,
                    tags=tuple(str(t) for t in (raw_tags or [])),
                    difficulty=str(meta.get("difficulty") or ""),
                    url=str(meta.get("source_question_url") or ""),
                    score=float(hit.get("score", 0.0)),
                )
            )
        return items[:limit]


class MianshiyaSource:
    """面试鸭只读参考源 A 方案：默认关闭；只取标题/标签/难度/链接，绝不读取题解正文。"""

    # 白名单字段：只允许从响应中抽取标题、标签、难度、链接；题解/答案/解析类字段一律丢弃
    _ALLOWED_TITLE_KEYS = ("title", "question", "questionTitle", "name")
    _ALLOWED_TAG_KEYS = ("tags", "tagList", "tagNames", "label")
    _ALLOWED_DIFFICULTY_KEYS = ("difficulty", "level", "difficultyLevel")
    _ALLOWED_ID_KEYS = ("questionId", "id", "question_id", "uuid")
    _ALLOWED_URL_KEYS = ("url", "link", "questionUrl", "href")

    def __init__(
        self,
        base_url: str = "https://www.mianshiya.com",
        *,
        timeout_seconds: float = 2.0,
        max_results: int = 5,
        enabled: bool = False,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = max(0.1, float(timeout_seconds))
        self.max_results = max(1, min(int(max_results), 5))
        self.enabled = bool(enabled)
        self._client = client
        self.last_error: str = ""

    def _headers(self) -> dict[str, str]:
        return {"Accept": "application/json", "User-Agent": "ai-recruiting-copilot/0.1 (+reference-only)"}

    def search(self, query: str, *, limit: int = 5) -> list[ReferenceItem]:
        if not self.enabled:
            return []
        if not query or not query.strip():
            return []
        cap = max(1, min(int(limit), self.max_results, 5))
        params = {"keyword": query.strip()[:100], "pageSize": cap, "pageNum": 1}
        try:
            if self._client is not None:
                resp = self._client.get(
                    f"{self.base_url}/api/question/search", params=params, timeout=self.timeout_seconds, headers=self._headers()
                )
            else:
                with httpx.Client(timeout=self.timeout_seconds, headers=self._headers()) as client:
                    resp = client.get(f"{self.base_url}/api/question/search", params=params)
        except httpx.TimeoutException:
            self._fail("请求超时（>%.1fs），已跳过面试鸭参考源" % self.timeout_seconds)
            return []
        except httpx.HTTPError as exc:
            self._fail(f"网络错误 {type(exc).__name__}: {redact_text(str(exc))[:120]}，已跳过面试鸭参考源")
            return []
        if resp.status_code >= 400:
            self._fail(f"HTTP {resp.status_code}，已跳过面试鸭参考源")
            return []
        try:
            payload = resp.json()
        except ValueError:
            self._fail("响应非 JSON，已跳过面试鸭参考源")
            return []
        if isinstance(payload, dict) and payload.get("code") not in (None, 0, 200, "0", "200"):
            if str(payload.get("code")) == "40102":
                self._fail("接口返回 40102（权限不足），已跳过面试鸭参考源")
                return []
            self._fail(f"接口返回非成功码 {payload.get('code')}，已跳过面试鸭参考源")
            return []
        records = self._extract_records(payload)
        out: list[ReferenceItem] = []
        for rec in records:
            if len(out) >= cap:
                break
            item = self._extract_item(rec)
            if item is not None:
                out.append(item)
        return out

    def _fail(self, reason: str) -> None:
        self.last_error = reason
        logger.warning("mianshiya 参考源降级跳过: %s", reason)

    def _extract_records(self, payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            return [r for r in payload if isinstance(r, dict)]
        if not isinstance(payload, dict):
            return []
        data = payload.get("data")
        if isinstance(data, list):
            return [r for r in data if isinstance(r, dict)]
        if isinstance(data, dict):
            for key in ("records", "list", "items", "rows", "questions"):
                val = data.get(key)
                if isinstance(val, list):
                    return [r for r in val if isinstance(r, dict)]
        for key in ("records", "list", "items", "questions"):
            val = payload.get(key)
            if isinstance(val, list):
                return [r for r in val if isinstance(r, dict)]
        return []

    def _extract_item(self, rec: Mapping[str, Any]) -> ReferenceItem | None:
        title = ""
        for key in self._ALLOWED_TITLE_KEYS:
            val = rec.get(key)
            if isinstance(val, str) and val.strip():
                title = val.strip()[:200]
                break
        if not title:
            return None
        raw_tags: list[str] = []
        for key in self._ALLOWED_TAG_KEYS:
            val = rec.get(key)
            if isinstance(val, list):
                for t in val:
                    if isinstance(t, str) and t.strip():
                        raw_tags.append(t.strip()[:40])
                    elif isinstance(t, dict):
                        name = t.get("name") or t.get("title") or t.get("tagName")
                        if isinstance(name, str) and name.strip():
                            raw_tags.append(name.strip()[:40])
                break
            if isinstance(val, str) and val.strip():
                raw_tags = [s.strip()[:40] for s in re.split(r"[,，、]", val) if s.strip()]
                break
        difficulty = ""
        for key in self._ALLOWED_DIFFICULTY_KEYS:
            val = rec.get(key)
            if isinstance(val, (str, int)) and str(val).strip():
                difficulty = str(val).strip()[:20]
                break
        qid = ""
        for key in self._ALLOWED_ID_KEYS:
            val = rec.get(key)
            if isinstance(val, (str, int)) and str(val).strip():
                qid = str(val).strip()[:80]
                break
        url = ""
        for key in self._ALLOWED_URL_KEYS:
            val = rec.get(key)
            if isinstance(val, str) and val.strip():
                url = val.strip()[:500]
                break
        if not url and qid:
            url = f"{self.base_url}/question/{qid}"
        return ReferenceItem(
            source="mianshiya",
            source_question_id=qid or f"mianshiya-{abs(hash(title)) % 10**8}",
            title=title,
            tags=tuple(dict.fromkeys(raw_tags))[:8],
            difficulty=difficulty,
            url=url,
            score=0.0,
        )


class CompositeReferenceSource:
    """本地题库（必选）+ 面试鸭（可选，失败跳过不阻断）。"""

    def __init__(self, local: QuestionReferenceSource, mianshiya: MianshiyaSource | None = None) -> None:
        self.local = local
        self.mianshiya = mianshiya
        # D-RAG-03：保存本地检索结果的降级/后端事实（面试鸭失败不改变本地事实）
        self.last_result: RetrievalResult | None = None

    def search(self, query: str, *, limit: int = 5) -> list[ReferenceItem]:
        cap = max(1, min(int(limit), 5))
        local_items = self.local.search(query, limit=cap)
        self.last_result = getattr(self.local, "last_result", None)
        extra: list[ReferenceItem] = []
        if self.mianshiya is not None and self.mianshiya.enabled:
            try:
                extra = self.mianshiya.search(query, limit=cap)
            except Exception as exc:  # noqa: BLE001 - 面试鸭失败必须跳过，不阻断主线
                logger.warning("mianshiya 参考源异常跳过: %s", redact_text(str(exc))[:160])
                extra = []
        seen = {(i.source, i.source_question_id) for i in local_items}
        merged = list(local_items)
        for item in extra:
            key = (item.source, item.source_question_id)
            if key in seen:
                continue
            seen.add(key)
            merged.append(item)
        return merged[:cap]


def build_reference_source(
    settings: Any | None = None,
    *,
    retriever: KnowledgeRetriever | None = None,
    client: httpx.Client | None = None,
) -> tuple[CompositeReferenceSource, dict[str, Any]]:
    """构造出题参考源：本地题库默认；面试鸭仅当 MIANSHIYA_ENABLED=true 才启用。"""
    if settings is None:
        from app.core.settings import load_settings

        settings = load_settings()
    if retriever is None:
        retriever, _ = build_knowledge_retriever(settings)
    local = LocalBankReferenceSource(retriever)
    enabled = bool(getattr(settings, "mianshiya_enabled", False))
    timeout = float(getattr(settings, "mianshiya_timeout_seconds", 2.0) or 2.0)
    max_results = int(getattr(settings, "mianshiya_max_results", 5) or 5)
    base_url = str(getattr(settings, "mianshiya_base_url", "https://www.mianshiya.com") or "")
    mianshiya = MianshiyaSource(
        base_url,
        timeout_seconds=timeout,
        max_results=max_results,
        enabled=enabled,
        client=client,
    ) if enabled else None
    # D-RAG-03：info 不再丢弃检索器降级/后端事实（rag 嵌套 + 扁平关键字段，便于题集/报告/health 透传）
    info = {
        "local_bank": True,
        "mianshiya_enabled": enabled,
        "mianshiya_timeout_seconds": timeout,
        "mianshiya_max_results": max(1, min(max_results, 5)),
        "rag": retriever.info.to_dict(),
        "degraded": bool(retriever.info.degraded),
        "degraded_reason": str(retriever.info.fallback_reason or ""),
        "embedding_backend": str(retriever.info.embedding_backend),
        "reranker_backend": str(retriever.info.reranker_backend),
    }
    if enabled:
        logger.info("reference_source mianshiya=enabled timeout=%.1fs max_results=%s（只取标题/标签/难度/链接）", timeout, info["mianshiya_max_results"])
    else:
        logger.info("reference_source mianshiya=disabled（默认关闭，仅使用本地题库）")
    return CompositeReferenceSource(local, mianshiya), info


# --------------------------------------------------------------------------- #
# 供 question-gen 节点调用的轻量入口（失败不阻断出题，但记录显式原因）
# --------------------------------------------------------------------------- #
def build_reference_query(job: Mapping[str, Any] | None, required_gaps: Iterable[str] = (), gap_texts: Mapping[str, Any] | None = None) -> str:
    job = job or {}
    parts: list[str] = [str(job.get("title") or ""), str(job.get("domain") or "")]
    parts.extend(str(m) for m in (job.get("must_have") or []))
    parts.extend(str(g) for g in required_gaps)
    if gap_texts:
        parts.extend(str(v) for v in gap_texts.values())
    return " ".join(p for p in parts if p).strip()[:500]


def _reference_source_retriever(
    source: QuestionReferenceSource | None,
    retriever: KnowledgeRetriever | None,
) -> KnowledgeRetriever | None:
    """从出题参考源回溯其本地检索器（用于状态事实透传，不强依赖具体实现类型）。"""
    if retriever is not None:
        return retriever
    local = getattr(source, "local", None)
    candidate = getattr(local, "retriever", None)
    if isinstance(candidate, KnowledgeRetriever):
        return candidate
    return None


def _reference_source_result(source: QuestionReferenceSource | None) -> RetrievalResult | None:
    """读取参考源最近一次本地检索结果（若无则返回 None，不猜测/不伪造降级事实）。"""
    result = getattr(source, "last_result", None)
    if isinstance(result, RetrievalResult):
        return result
    local = getattr(source, "local", None)
    local_result = getattr(local, "last_result", None)
    if isinstance(local_result, RetrievalResult):
        return local_result
    return None


def _rag_fact_for_reference(
    *,
    retriever: KnowledgeRetriever | None,
    source: QuestionReferenceSource | None,
    query: str,
    reference_count: int,
    forced_reason: str = "",
) -> dict[str, Any]:
    """汇总单次出题参考检索的 RAG 事实：后端、degraded、原因、双 backend 与命中数。"""
    info = getattr(retriever, "info", None)
    if isinstance(info, VectorStoreInfo):
        status = _status_from_info(info)
    else:
        status = get_last_rag_status()
    result = _reference_source_result(source)
    if isinstance(result, RetrievalResult):
        info_degraded = bool(info.degraded) if isinstance(info, VectorStoreInfo) else False
        degraded = bool(result.degraded or info_degraded)
        reason = result.degraded_reason or (str(status.get("degraded_reason") or "") if degraded else "")
        status.update(
            {
                "backend": result.backend,
                "fallback": result.backend != "milvus",
                "degraded": degraded,
                "degraded_reason": reason,
                "embedding_backend": result.embedding_backend or status.get("embedding_backend", HASH_BACKEND),
                "reranker_backend": result.reranker_backend or status.get("reranker_backend", HASH_BACKEND),
            }
        )
        if result.backend != "milvus":
            status["fallback_reason"] = reason
    if forced_reason:
        status["degraded"] = True
        status["fallback"] = True
        status["degraded_reason"] = forced_reason
        status["fallback_reason"] = forced_reason
    if isinstance(info, VectorStoreInfo) or isinstance(result, RetrievalResult):
        status["built"] = True
    status["query"] = query
    status["reference_count"] = int(reference_count)
    status["updated_at"] = _utc_now()
    return status


def reference_search_for_question(
    *,
    job: Mapping[str, Any] | None,
    required_gaps: Iterable[str] = (),
    gap_texts: Mapping[str, Any] | None = None,
    settings: Any | None = None,
    limit: int = 5,
    retriever: KnowledgeRetriever | None = None,
    source: QuestionReferenceSource | None = None,
) -> dict[str, Any]:
    """出题参考检索（含 RAG 状态事实）：返回 ``{"hits": [...], "rag": {...}}``。

    D-RAG-03：正常/降级/失败均把后端与降级原因随题集落盘并更新进程内状态；
    任何失败显式降级为空参考（双 hash），不抛异常、不阻断出题。
    """
    query = build_reference_query(job, required_gaps, gap_texts)
    try:
        if not query:
            rag = _rag_fact_for_reference(
                retriever=_reference_source_retriever(source, retriever),
                source=source,
                query="",
                reference_count=0,
            )
            return {"hits": [], "rag": rag}
        if settings is None and retriever is None and _reference_source_retriever(source, retriever) is None:
            from app.core.settings import load_settings

            settings = load_settings()
        if retriever is None:
            retriever = _reference_source_retriever(source, retriever)
        if retriever is None:
            retriever, _ = build_knowledge_retriever(settings)
        if source is None:
            source, _ = build_reference_source(settings, retriever=retriever)
        items = source.search(query, limit=limit)
        hits = [item.to_dict() for item in items]
        rag = _rag_fact_for_reference(
            retriever=retriever,
            source=source,
            query=query,
            reference_count=len(hits),
        )
        rag["built"] = True
        rag["updated_at"] = _utc_now()
        record_rag_status(rag)
        return {"hits": hits, "rag": rag}
    except Exception as exc:  # noqa: BLE001 - 参考检索失败不阻断出题
        reason = (
            "参考检索失败，显式降级为空参考（embedding_backend=hash，reranker_backend=hash）: "
            f"{type(exc).__name__}: {redact_text(str(exc))[:200]}"
        )
        logger.warning("kb-search 参考检索失败，降级为空参考: %s", redact_text(str(exc))[:200])
        rag = _rag_fact_for_reference(
            retriever=_reference_source_retriever(source, retriever),
            source=source,
            query=query,
            reference_count=0,
            forced_reason=reason,
        )
        # 检索失败后按显式降级口径（双 hash）呈现，不冒充 BGE/Milvus 后端事实
        rag["backend"] = "local_seed"
        rag["embedding_backend"] = HASH_BACKEND
        rag["reranker_backend"] = HASH_BACKEND
        rag["fallback"] = True
        rag["built"] = True
        rag["updated_at"] = _utc_now()
        record_rag_status(rag)
        return {"hits": [], "rag": rag}


def reference_hits_for_question(
    *,
    job: Mapping[str, Any] | None,
    required_gaps: Iterable[str] = (),
    gap_texts: Mapping[str, Any] | None = None,
    settings: Any | None = None,
    limit: int = 5,
    retriever: KnowledgeRetriever | None = None,
    source: QuestionReferenceSource | None = None,
) -> list[dict[str, Any]]:
    """构造出题参考命中（仅安全字段，兼容旧调用）；失败返回空列表，不阻断出题。"""
    return reference_search_for_question(
        job=job,
        required_gaps=required_gaps,
        gap_texts=gap_texts,
        settings=settings,
        limit=limit,
        retriever=retriever,
        source=source,
    )["hits"]
