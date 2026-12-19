"""领域枚举与学历等级（单一事实源）。

口径来源：MODULE_DESIGN §5 跨模块数据契约 + Mod-04 / Mod-05 / Mod-06。
"""
from __future__ import annotations

from enum import Enum


class DegreeLevel(str, Enum):
    UNKNOWN = "unknown"
    HIGH_SCHOOL = "high_school"
    ASSOCIATE = "associate"
    BACHELOR = "bachelor"
    MASTER = "master"
    DOCTORATE = "doctorate"


# 学历等级序号：只用于与 JobSpec.min_degree 比较；unknown 不参与比较（转人工）
DEGREE_RANK: dict[DegreeLevel, int] = {
    DegreeLevel.HIGH_SCHOOL: 1,
    DegreeLevel.ASSOCIATE: 2,
    DegreeLevel.BACHELOR: 3,
    DegreeLevel.MASTER: 4,
    DegreeLevel.DOCTORATE: 5,
}


def degree_rank(level: DegreeLevel | str | None) -> int | None:
    """返回学历序号；unknown/None 返回 None（由 hard_filter 判 needs_manual_education）。"""
    if level is None:
        return None
    if isinstance(level, str):
        try:
            level = DegreeLevel(level)
        except ValueError:
            return None
    return DEGREE_RANK.get(level)


class DocumentKind(str, Enum):
    JD = "jd"
    RESUME = "resume"


class ParseStatus(str, Enum):
    PARSED = "parsed"
    NEEDS_OCR = "needs_ocr"
    NEEDS_PASSWORD = "needs_password"
    FAILED = "failed"


class DimensionStatus(str, Enum):
    SCORED = "scored"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"   # 核心维缺证据：不按 0 分计，总分置 null
    OPTIONAL_MISSING = "optional_missing"             # 可选成果维无证据：强制 0 分、quote 为空


class ScoreStatus(str, Enum):
    SCORED = "scored"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class DecisionSuggestion(str, Enum):
    STRONG_RECOMMEND = "强烈推进"
    RECOMMEND = "建议面试"
    HOLD = "待定"
    NOT_RECOMMEND = "不推进"
    PENDING_MANUAL = "待人工核实"


class HardGateStatus(str, Enum):
    PASSED = "passed"
    REJECTED = "rejected_hard_gate"
    NEEDS_MANUAL = "needs_manual_education"


class QuestionDifficulty(str, Enum):
    BASIC = "基础"
    INTERMEDIATE = "进阶"
    CHALLENGING = "挑战"


class QuestionCategory(str, Enum):
    TECH_DEEP_DIVE = "技术深挖"
    PROJECT = "项目经历"
    SCENARIO = "场景设计"
    BEHAVIORAL = "行为面"
    MOTIVATION = "动机与稳定性"


class QuestionSetStatus(str, Enum):
    DRAFT = "draft"
    LOCKED = "locked"
    UNQUALIFIED = "unqualified"


class TurnAction(str, Enum):
    ASK_NEW = "ask_new"
    FOLLOW_UP = "follow_up"
    PROBE_EVIDENCE = "probe_evidence"
    CHALLENGE_CONTRADICTION = "challenge_contradiction"
    TRANSITION_PHASE = "transition_phase"
    END_INTERVIEW = "end_interview"


# 计入单题追问预算的动作（config/interview.yaml 同步声明）
FOLLOW_UP_ACTIONS: frozenset[TurnAction] = frozenset(
    {TurnAction.FOLLOW_UP, TurnAction.PROBE_EVIDENCE, TurnAction.CHALLENGE_CONTRADICTION}
)


class HRDecision(str, Enum):
    PASS = "通过"
    HOLD = "待定"
    REJECT = "驳回"
    ELIMINATE = "淘汰"


class RerunFrom(str, Enum):
    MATCH_DRAFT = "match_draft"
    EXTRACT_PROFILE = "extract_profile"


class RunStatus(str, Enum):
    """场景一运行状态（两种挂起模型：hr_gate 待定为 interrupt；终态落库 END）。"""

    PENDING = "pending"
    AWAITING_HR = "awaiting_hr"                       # hr_gate 待定：图内循环 interrupt
    REJECTED_HARD_GATE = "rejected_hard_gate"         # 终态，只读
    NEEDS_MANUAL_EDUCATION = "needs_manual_education" # 终态，只读
    REJECTED_BY_HR = "rejected_by_hr"                 # 终态，只读
    UNQUALIFIED = "unqualified"                       # 终态，只读
    COMPLETED = "completed"                           # 终态，只读
    ERROR = "error"


class Recommendation(str, Enum):
    STRONG_YES = "强烈推荐"
    YES = "推荐"
    HOLD = "待定"
    NO = "不推荐"


class InterviewPhase(str, Enum):
    OPENING = "开场"
    RESUME_CHECK = "简历核实"
    TECH_DEEP_DIVE = "技术深挖"
    SCENARIO_BEHAVIOR = "场景/行为"
    CLOSING = "反问/收尾"


class LLMMode(str, Enum):
    MOCK = "mock"
    REAL = "real"
