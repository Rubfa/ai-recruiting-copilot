"""检索侧确定性纯函数：RRF 融合与断崖截断（M0 先落确定性实现；M3 接 Milvus/Chroma）。

口径：MODULE_DESIGN Mod-05 / docs/reviews/m0-lead-decisions-001.md：
- 断崖：相邻分数差 abs_gap >= 0.5 或 rel_gap >= 25% → 截断；TopK 下限 3、上限 10；
  无断崖时取上限内全部（不是取满 lower bound）；候选不足下限时全部保留。
- 旧项目 `_cliff_cutoff` 的 `gap >= 0.15` 写死、无相对差、无下限过滤全部不沿用。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

DEFAULT_ABS_GAP = 0.5
DEFAULT_REL_GAP = 0.25
DEFAULT_MIN_TOP_K = 3
DEFAULT_MAX_TOP_K = 10
DEFAULT_RRF_K = 60


def _cliff_params(cfg: dict[str, Any] | None) -> tuple[float, float, int, int]:
    cfg = cfg or {}
    abs_gap = float(cfg.get("abs_gap", DEFAULT_ABS_GAP))
    rel_gap = float(cfg.get("rel_gap", DEFAULT_REL_GAP))
    min_top_k = int(cfg.get("min_top_k", DEFAULT_MIN_TOP_K))
    max_top_k = int(cfg.get("max_top_k", DEFAULT_MAX_TOP_K))
    if min_top_k < 1 or max_top_k < min_top_k:
        raise ValueError("断崖截断参数非法：需 1 <= min_top_k <= max_top_k")
    return abs_gap, rel_gap, min_top_k, max_top_k


@dataclass(frozen=True)
class CliffResult:
    kept: list[dict[str, Any]] = field(default_factory=list)
    cutoff_at: int | None = None  # 截断后保留条数；None 表示未触发断崖/上限截断
    reason: str = ""


def cliff_cutoff(
    docs: list[dict[str, Any]],
    cfg: dict[str, Any] | None = None,
) -> CliffResult:
    """按 `score` 降序排列后做断崖截断。

    - 仅保留 `max_top_k` 以内的候选再判断
    - 从第 `min_top_k` 名开始看相邻 gap（不允许截到下限以下）
    - 任一处 abs_gap >= 阈值 或 rel_gap = gap / |s_i| >= 阈值 → 在 gap 处截断
    - 无断崖 → 保留上限内全部候选
    """
    abs_gap, rel_gap, min_top_k, max_top_k = _cliff_params(cfg)
    ordered = sorted(
        (dict(d) for d in docs),
        key=lambda d: (-float(d.get("score", 0.0)), str(d.get("id", ""))),
    )
    n = len(ordered)
    if n <= min_top_k:
        return CliffResult(kept=ordered, cutoff_at=None, reason="候选数不超过下限，全部保留")
    window = ordered[:max_top_k]
    m = len(window)
    for i in range(min_top_k - 1, m - 1):
        hi = float(window[i].get("score", 0.0))
        lo = float(window[i + 1].get("score", 0.0))
        gap = hi - lo
        if gap <= 0:
            continue
        denom = abs(hi) if abs(hi) > 1e-12 else 1.0
        rel = gap / denom
        if gap >= abs_gap or rel >= rel_gap:
            kept = window[: i + 1]
            return CliffResult(
                kept=kept,
                cutoff_at=len(kept),
                reason=(
                    f"断崖截断：第 {i + 1} 名与第 {i + 2} 名 gap={gap:.4f}，rel={rel:.1%}"
                    f"（阈值 abs_gap={abs_gap} 或 rel_gap={rel_gap:.0%}），保留前 {len(kept)} 条"
                ),
            )
    if n > max_top_k:
        return CliffResult(kept=window, cutoff_at=max_top_k, reason=f"无断崖，按上限 {max_top_k} 截断")
    return CliffResult(kept=window, cutoff_at=None, reason="无断崖，保留上限内全部")


def rrf_merge(
    result_lists: list[list[dict[str, Any]]],
    weights: list[float],
    *,
    rrf_k: int = DEFAULT_RRF_K,
    max_results: int = DEFAULT_MAX_TOP_K,
    id_key: str = "id",
) -> list[dict[str, Any]]:
    """加权 RRF：score(d) = Σ_i weight_i / (k + rank_i)，rank 从 1 起；按 id 去重、确定性排序。

    输出每条保留原始字段并附加 `rrf_score`、`rrf_hits`（各来源 rank 列表）。
    """
    if len(result_lists) != len(weights):
        raise ValueError("result_lists 与 weights 长度必须一致")
    if rrf_k < 1:
        raise ValueError("rrf_k 必须 >= 1")
    merged: dict[str, dict[str, Any]] = {}
    scores: dict[str, float] = {}
    hits: dict[str, list[int]] = {}
    for lst, weight in zip(result_lists, weights):
        for rank, doc in enumerate(lst, start=1):
            doc_id = str(doc.get(id_key, ""))
            if not doc_id:
                raise ValueError("RRF 输入文档缺少 id")
            if doc_id not in merged:
                merged[doc_id] = dict(doc)
                scores[doc_id] = 0.0
                hits[doc_id] = []
            scores[doc_id] += float(weight) / (rrf_k + rank)
            hits[doc_id].append(rank)
    ordered_ids = sorted(merged, key=lambda k: (-scores[k], k))[:max_results]
    out: list[dict[str, Any]] = []
    for doc_id in ordered_ids:
        item = merged[doc_id]
        item["rrf_score"] = round(scores[doc_id], 8)
        item["rrf_hits"] = list(hits[doc_id])
        out.append(item)
    return out
