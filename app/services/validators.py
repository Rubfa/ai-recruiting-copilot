"""Mod-05 题单校验 + Mod-06 TurnPlan 确定性 validator（全部代码计算，不交给 LLM 自证）。

口径：
- 题单：题量 ≥ min_questions；每题 assess_points / 5-3-1 锚点 / 难度非空；三档难度均出现且满足配额；
  must_have 覆盖 100%；高危 gap 覆盖 100%；why / 证据引用有效；题干规范化 Jaccard ≥ 0.85 判重；
  歧视/越界词过滤。
- 面试计划：动作白名单；单题追问默认 ≤2（代码硬上限 2）；总轮次上限；不重复问题；优先补缺口；
  非法 → 确定性 fallback。
"""
from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable

from app.domain.enums import (
    FOLLOW_UP_ACTIONS,
    QuestionCategory,
    QuestionDifficulty,
    TurnAction,
)
from app.domain.models import (
    JobSpec,
    Question,
    QuestionSet,
    TurnPlan,
    TurnPlanValidation,
)

DISCRIMINATION_TERMS: tuple[str, ...] = (
    "性别",
    "年龄",
    "婚育",
    "已婚",
    "未婚",
    "怀孕",
    "籍贯",
    "民族",
    "宗教",
    "政治面貌",
    "星座",
    "血型",
)

DIFFICULTY_ORDER: tuple[QuestionDifficulty, ...] = (
    QuestionDifficulty.BASIC,
    QuestionDifficulty.INTERMEDIATE,
    QuestionDifficulty.CHALLENGING,
)

MIN_QUESTION_CHARS = 8


# --------------------------------------------------------------------------- #
# 文本规范化与判重
# --------------------------------------------------------------------------- #
def normalize_question_text(text: str) -> str:
    """只保留字母数字（含 CJK），去掉空白与标点，小写化。"""
    out = []
    for ch in text.lower():
        cat = unicodedata.category(ch)
        if cat.startswith(("P", "Z", "S", "C")):
            continue
        if ch.isalnum():
            out.append(ch)
    return "".join(out)


def _shingles(norm: str) -> set[str]:
    if not norm:
        return set()
    if len(norm) == 1:
        return {norm}
    return {norm[i : i + 2] for i in range(len(norm) - 1)}


def jaccard_similarity(a: str, b: str) -> float:
    """规范化后字符 bigram 的 Jaccard 相似度（确定性判重）。"""
    sa, sb = _shingles(normalize_question_text(a)), _shingles(normalize_question_text(b))
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


# --------------------------------------------------------------------------- #
# 题单校验
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class QuestionValidationResult:
    passed: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    duplicate_pairs: list[tuple[str, str]] = field(default_factory=list)
    difficulty_counts: dict[str, int] = field(default_factory=dict)
    must_have_missing: list[str] = field(default_factory=list)
    gap_missing: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.passed:
            return "题单校验通过"
        return "题单校验未通过：" + "；".join(self.errors)


def compute_coverage(
    questions: Iterable[Question],
    job: JobSpec,
    required_gaps: Iterable[str] | None = None,
) -> dict[str, Any]:
    """计算 must_have 与高危 gap 的覆盖映射（确定性，写入 coverage_json）。"""
    must_have: dict[str, list[str]] = {m: [] for m in job.must_have}
    for q in questions:
        for ref in q.must_have_refs:
            if ref in must_have and q.id not in must_have[ref]:
                must_have[ref].append(q.id)
    gaps: dict[str, list[str]] = {}
    gap_refs = [str(g) for g in (required_gaps or [])]
    for q in questions:
        qgaps = list(getattr(q, "target_gaps", []) or [])
        # 兼容：未显式给 target_gaps 时，允许 coverage_json 已声明的映射延续（由调用方合并）
        for g in qgaps:
            if g in gap_refs and q.id not in gaps.setdefault(g, []):
                gaps[g].append(q.id)
    for g in gap_refs:
        gaps.setdefault(g, [])
    return {"must_have": must_have, "gaps": gaps}


def validate_question_set(
    question_set: QuestionSet,
    job: JobSpec,
    cfg: dict[str, Any],
    *,
    required_gaps: Iterable[str] | None = None,
    known_evidence_ids: set[str] | None = None,
    previous_questions: Iterable[str] | None = None,
) -> QuestionValidationResult:
    """题单 validator：全部确定性检查；errors 非空即不通过（由调用方走补题 / unqualified）。"""
    errors: list[str] = []
    warnings: list[str] = []
    questions = list(question_set.questions)
    req_gaps = [str(g) for g in (required_gaps or [])]

    # 1. 数量与 id 唯一
    min_q = int(cfg.get("min_questions", 10))
    if len(questions) < min_q:
        errors.append(f"题量不足：{len(questions)} < {min_q}")
    if not questions:
        return QuestionValidationResult(passed=False, errors=errors + ["题单为空"], gap_missing=req_gaps)
    ids = [q.id for q in questions]
    if len(ids) != len(set(ids)):
        errors.append("题目 id 重复")
    if job.job_id and question_set.job_id and question_set.job_id != job.job_id:
        errors.append(f"题单 job_id {question_set.job_id} 与岗位 {job.job_id} 不一致")

    # 2. 单题字段
    follow_cfg = cfg.get("follow_ups") or {}
    fu_min = int(follow_cfg.get("min", 2))
    fu_max = int(follow_cfg.get("max", 3))
    valid_categories = {c.value for c in QuestionCategory}
    valid_difficulties = {d.value for d in QuestionDifficulty}
    for q in questions:
        if not q.question or len(q.question.strip()) < MIN_QUESTION_CHARS:
            errors.append(f"{q.id}: 题干为空或过短（< {MIN_QUESTION_CHARS} 字）")
        if not q.why_this_candidate or not q.why_this_candidate.strip():
            errors.append(f"{q.id}: why_this_candidate 为空（必须说明为何考这题）")
        if not q.assess_points or any(not str(p).strip() for p in q.assess_points):
            errors.append(f"{q.id}: assess_points 为空或含空项")
        anchors = [q.anchors.excellent, q.anchors.qualified, q.anchors.unqualified]
        if any(not str(a).strip() for a in anchors):
            errors.append(f"{q.id}: 5/3/1 锚点存在空值")
        elif len({str(a).strip() for a in anchors}) < 3:
            errors.append(f"{q.id}: 5/3/1 锚点内容重复，无法区分档位")
        if len(q.follow_ups) < fu_min or len(q.follow_ups) > fu_max:
            errors.append(f"{q.id}: 追问数 {len(q.follow_ups)} 不在 [{fu_min}, {fu_max}]")
        if any(not str(f).strip() for f in q.follow_ups):
            errors.append(f"{q.id}: 追问存在空项")
        cat_val = q.category.value if hasattr(q.category, "value") else str(q.category)
        if cat_val not in valid_categories:
            errors.append(f"{q.id}: 未知题型 {cat_val}")
        diff_val = q.difficulty.value if hasattr(q.difficulty, "value") else str(q.difficulty)
        if diff_val not in valid_difficulties:
            errors.append(f"{q.id}: 未知难度 {diff_val}")
        if not q.evidence_refs:
            errors.append(f"{q.id}: evidence_refs 为空（须带证据引用）")
        elif known_evidence_ids is not None:
            unknown = [e for e in q.evidence_refs if e not in known_evidence_ids]
            if unknown:
                errors.append(f"{q.id}: evidence_refs 引用不存在: {unknown}")
        for ref in q.must_have_refs:
            if ref not in job.must_have and ref not in job.nice_to_have:
                warnings.append(f"{q.id}: must_have_refs 引用未在 JD 中声明: {ref}")
        text_for_scope = " ".join(
            [q.question, q.why_this_candidate, *q.assess_points, *q.follow_ups]
        )
        hits = [t for t in DISCRIMINATION_TERMS if t in text_for_scope]
        if hits:
            errors.append(f"{q.id}: 含歧视/越界词 {hits}")

    # 3. 难度分布：三档均出现 + 配额
    counts = {d.value: 0 for d in DIFFICULTY_ORDER}
    for q in questions:
        dv = q.difficulty.value if hasattr(q.difficulty, "value") else str(q.difficulty)
        if dv in counts:
            counts[dv] += 1
    missing_levels = [k for k, v in counts.items() if v == 0]
    if missing_levels:
        errors.append(f"难度三档未全部出现，缺少 {missing_levels}")
    quota = cfg.get("difficulty_quota") or {}
    for level in DIFFICULTY_ORDER:
        want = int(quota.get(level.value, 0))
        if want and counts[level.value] != want:
            errors.append(f"难度配额不符：{level.value} 期望 {want}，实际 {counts[level.value]}")

    # 4. must_have 覆盖 100%
    covered_mh: dict[str, list[str]] = {m: [] for m in job.must_have}
    for q in questions:
        for ref in q.must_have_refs:
            if ref in covered_mh and q.id not in covered_mh[ref]:
                covered_mh[ref].append(q.id)
    must_have_missing = [m for m, qids in covered_mh.items() if not qids]
    if must_have_missing:
        errors.append(f"must_have 未覆盖：{must_have_missing}")

    # 5. 高危 gap 覆盖 100%：必须以题目 target_gaps 重算，coverage_json.gaps 只作输出/对照。
    # 任何声明与重算不一致都 fail-closed（伪造 gaps 映射不能绕过覆盖校验）。
    computed_gaps: dict[str, list[str]] = {g: [] for g in req_gaps}
    for q in questions:
        for g in (getattr(q, "target_gaps", None) or []):
            gs = str(g)
            if gs in computed_gaps and q.id not in computed_gaps[gs]:
                computed_gaps[gs].append(q.id)
    declared_raw = (question_set.coverage_json or {}).get("gaps", {})
    declared_gaps: dict[str, list[str]] = {}
    if not isinstance(declared_raw, dict):
        errors.append("coverage_json.gaps 结构非法（必须为对象）")
    else:
        for g, qids in declared_raw.items():
            if not isinstance(qids, list):
                errors.append(f"coverage_json.gaps[{g}] 结构非法（必须为题号数组）")
                continue
            declared_gaps[str(g)] = [str(x) for x in qids]
        all_keys = sorted(set(computed_gaps) | set(declared_gaps))
        for g in all_keys:
            computed_ids = computed_gaps.get(g)
            declared_ids = declared_gaps.get(g)
            if computed_ids is None or declared_ids is None or set(computed_ids) != set(declared_ids):
                errors.append(
                    f"coverage_json.gaps 与题目 target_gaps 不一致：gap={g} "
                    f"声明={declared_ids if declared_ids is not None else '缺失'} "
                    f"重算={computed_ids if computed_ids is not None else '缺失'}"
                )
    gap_missing = [g for g in req_gaps if not computed_gaps.get(g)]
    if gap_missing:
        errors.append(f"高危 gap 未覆盖：{gap_missing}")

    # 6. 判重：Jaccard >= 阈值（整套题单内，包含完全相同题干）
    threshold = float((cfg.get("dedupe") or {}).get("jaccard_threshold", 0.85))
    duplicate_pairs: list[tuple[str, str]] = []
    for i in range(len(questions)):
        for j in range(i + 1, len(questions)):
            sim = jaccard_similarity(questions[i].question, questions[j].question)
            if sim >= threshold:
                duplicate_pairs.append((questions[i].id, questions[j].id))
                errors.append(
                    f"重复题：{questions[i].id} 与 {questions[j].id} 相似度 {sim:.2f} ≥ {threshold}"
                )
    # 补题轮（整份重出）若声明了上一轮题干：完全相同题干仍直接判重（防止把旧题原样当新题）。
    prev_texts = [str(t) for t in (previous_questions or []) if str(t).strip()]
    if prev_texts:
        prev_norm = {normalize_question_text(t) for t in prev_texts}
        for q in questions:
            if normalize_question_text(q.question) in prev_norm:
                errors.append(f"重复题：{q.id} 与上一轮题单题干完全相同")

    return QuestionValidationResult(
        passed=not errors,
        errors=errors,
        warnings=warnings,
        duplicate_pairs=duplicate_pairs,
        difficulty_counts=counts,
        must_have_missing=must_have_missing,
        gap_missing=gap_missing,
    )


def compute_question_set_hash(question_set: QuestionSet) -> str:
    """题单内容哈希（含题干/锚点/引用/覆盖/快照，不含 hash 与 status 本身）。"""
    payload = {
        "id": question_set.id,
        "job_id": question_set.job_id,
        "version": question_set.version,
        "questions": [q.model_dump(mode="json", by_alias=True) for q in question_set.questions],
        "coverage_json": question_set.coverage_json,
        "config_snapshot": question_set.config_snapshot,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# Mod-06：TurnPlan 确定性校验 + fallback
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class TurnValidationContext:
    current_question_id: str | None = None
    follow_up_count: int = 0
    turn_count: int = 0
    asked_question_ids: tuple[str, ...] = ()
    answered_question_ids: tuple[str, ...] = ()
    uncovered_must_haves: tuple[str, ...] = ()
    end_requested: bool = False


def _question_gaps(q: Question) -> tuple[str, ...]:
    return tuple(str(g) for g in (getattr(q, "target_gaps", None) or []))


def _next_question(
    qs: QuestionSet,
    ctx: TurnValidationContext,
) -> tuple[Question | None, str | None]:
    """下一道未问题：优先补 must_have 缺口；返回 (question, target_gap)。"""
    asked = set(ctx.asked_question_ids)
    remaining = [q for q in qs.questions if q.id not in asked]
    if not remaining:
        return None, None
    uncovered = list(ctx.uncovered_must_haves)
    if uncovered:
        for u in uncovered:
            for q in remaining:
                if u in q.must_have_refs:
                    return q, u
    return remaining[0], None


def make_fallback_plan(
    qs: QuestionSet,
    ctx: TurnValidationContext,
    cfg: dict[str, Any],
) -> TurnPlan:
    """确定性回退：轮次用尽 / 题单问完 → end_interview；否则下一道未覆盖题（优先缺口）。"""
    max_turns = int(cfg.get("total_turns_max", 12))
    if ctx.turn_count >= max_turns:
        return TurnPlan(action=TurnAction.END_INTERVIEW, rationale="轮次预算已用尽：确定性收尾")
    nxt, gap = _next_question(qs, ctx)
    if nxt is None:
        return TurnPlan(action=TurnAction.END_INTERVIEW, rationale="题单已全部问完：确定性收尾")
    return TurnPlan(
        action=TurnAction.ASK_NEW,
        question_id=nxt.id,
        rationale=f"确定性回退：按覆盖缺口优先选择下一题 {nxt.id}",
        target_gap=gap,
    )


def validate_turn_plan(
    plan: TurnPlan,
    question_set: QuestionSet,
    ctx: TurnValidationContext,
    cfg: dict[str, Any],
) -> TurnPlanValidation:
    """校验面试官下一轮计划；非法时给出确定性 fallback 并作为 validated 生效。"""
    actions_cfg = [str(a) for a in (cfg.get("actions") or [])]
    if not actions_cfg:
        raise ValueError("interview 配置缺少 actions 白名单")
    whitelist = set(actions_cfg)
    fu_actions = {
        TurnAction(str(a)) for a in (cfg.get("follow_up_actions") or [a.value for a in FOLLOW_UP_ACTIONS])
    }
    fu_cap = min(int(cfg.get("follow_up_per_question_max", 2)), 2)  # 代码硬上限 2
    max_turns = int(cfg.get("total_turns_max", 12))
    qmap = {q.id: q for q in question_set.questions}
    asked = set(ctx.asked_question_ids)
    reasons: list[str] = []

    def reject(reason: str) -> TurnPlanValidation:
        reasons.append(reason)
        fallback = make_fallback_plan(question_set, ctx, cfg)
        return TurnPlanValidation(
            accepted=False, reasons=list(reasons), fallback=fallback, validated=fallback
        )

    action = plan.action
    if action.value not in whitelist:
        return reject(f"动作 {action.value} 不在动作白名单")

    # 轮次预算用尽：任何非 end_interview 计划一律拒绝
    if ctx.turn_count >= max_turns and action != TurnAction.END_INTERVIEW:
        return reject(f"轮次预算已用尽（{ctx.turn_count}/{max_turns}），必须 end_interview")

    if action == TurnAction.END_INTERVIEW:
        remaining = [q for q in question_set.questions if q.id not in asked]
        if ctx.turn_count < max_turns and remaining and not ctx.end_requested:
            return reject("轮次未用尽且仍有未问题目，非候选人/HR 请求不得提前结束")
        return TurnPlanValidation(accepted=True, validated=plan)

    if action == TurnAction.TRANSITION_PHASE:
        if plan.question_id is not None and ctx.current_question_id and plan.question_id != ctx.current_question_id:
            return reject("transition_phase 不得切换到非当前题")
        return TurnPlanValidation(accepted=True, validated=plan)

    if action == TurnAction.ASK_NEW:
        if not plan.question_id:
            return reject("ask_new 缺少 question_id")
        if plan.question_id not in qmap:
            return reject(f"ask_new 题目 {plan.question_id} 不在题单中")
        if plan.question_id in asked:
            return reject(f"重复提问：题目 {plan.question_id} 已问过")
        return TurnPlanValidation(accepted=True, validated=plan)

    if action in fu_actions:
        cur = ctx.current_question_id
        if not cur or cur not in qmap:
            return reject(f"{action.value} 缺少当前题上下文")
        if plan.question_id is not None and plan.question_id != cur:
            return reject(f"{action.value} 只能针对当前题 {cur}，不得指向 {plan.question_id}")
        if ctx.follow_up_count >= fu_cap:
            return reject(f"单题追问超额：{ctx.follow_up_count}/{fu_cap}（硬上限 2），必须进入下一题")
        return TurnPlanValidation(accepted=True, validated=plan)

    return reject(f"未知动作 {action.value}")
