"""运行错误脱敏摘要：把内部错误字符串压缩为「前缀:错误码:固定短中文提示」。

设计红线：
- 只输出结构化的前缀/错误码与固定中文提示，绝不回显原始消息正文、引号内容、堆栈或简历 PII；
- 错误码来源限定在错误串开头的安全标识符（小写 prefix / 大写 CODE），不做全文匹配；
- 未知错误统一兜底为 ``RUN_FAILED`` 通用提示，保证 API 响应与前端展示都不会泄漏原文。

供 API 脱敏响应与 resume-extract 失败重试（脱敏错误摘要）共用。
"""
from __future__ import annotations

import re

from app.core.redaction import redact_text
from app.services.pii import build_llm_redacted_text

# 结构化错误串形态：
#   prefix:CODE:detail（如 resume_extract_failed:RESUME_EVIDENCE_SCHEMA_INVALID:...）
#   CODE:detail（如 LLM_BAD_JSON:...）
#   prefix:detail（如 resume_extract_failed: resume-extract 返回结构不完整）
# 前缀白名单：仅允许后端已知生产者（graph._skill_error_text 调用点）使用的固定前缀；
# 不接受任意小写标识符（如用户可控文本以 "foo:" 开头时不得透出该前缀）。
KNOWN_ERROR_PREFIXES: tuple[str, ...] = (
    "resume_extract_failed",
    "question_gen_failed",
    "blue_team_failed",
    "reeval_failed",
    "ingest_failed",
    "extract_failed",
    "repair_failed",
    "match_failed",
)
# 固定前缀映射：前缀 -> 已知错误码（prefix:detail 形态无 CODE 时使用）。
PREFIX_CODE_MAP: dict[str, str] = {prefix: prefix.upper() for prefix in KNOWN_ERROR_PREFIXES}
_KNOWN_PREFIX_PATTERN = "|".join(
    re.escape(prefix) for prefix in sorted(KNOWN_ERROR_PREFIXES, key=len, reverse=True)
)
_PREFIX_CODE_RE = re.compile(rf"^({_KNOWN_PREFIX_PATTERN}):([A-Z][A-Z0-9_]+):")
_CODE_ONLY_RE = re.compile(r"^([A-Z][A-Z0-9_]+):")
_PREFIX_ONLY_RE = re.compile(rf"^({_KNOWN_PREFIX_PATTERN}):")

# 固定中文提示词表（后端与前端保持同一组错误码；新增错误码必须在此登记）。
ERROR_HINTS: dict[str, str] = {
    "RESUME_EVIDENCE_SCHEMA_INVALID": "简历证据输出格式不符合模板（list[str] 需字符串数组），请重试或联系管理员。",
    "RESUME_EVIDENCE_COVERAGE_INVALID": "简历证据覆盖校验未通过，请重试或联系管理员。",
    "RESUME_EVIDENCE_EXTRA_SECTIONS_FORBIDDEN": "简历抽取输出包含非法自造章节，已拒绝，请重试。",
    "RESUME_SECTION_SPLIT_FAILED": "简历章节切分失败，请检查简历格式后重试。",
    "RESUME_EXTRACT_FAILED": "简历抽取失败，请重试或联系管理员。",
    "LLM_BAD_JSON": "模型返回内容无法解析为 JSON，请重试。",
    "LLM_BAD_SCHEMA": "模型返回结构不符合模板，请重试。",
    "LLM_TIMEOUT": "模型调用超时，请重试。",
    "LLM_HTTP_ERROR": "模型服务暂时不可用，请稍后重试。",
    "LLM_CALL_FAILED": "模型调用失败，请稍后重试。",
    "LLM_EMPTY_OUTPUT": "模型返回空内容，请重试。",
    "LLM_BAD_RESPONSE": "模型响应异常，请稍后重试。",
    "INGEST_FAILED": "简历解析失败，请检查文件格式后重试。",
    "EXTRACT_FAILED": "候选人画像抽取失败，请重试。",
    "MATCH_FAILED": "匹配评分失败，请重试。",
    "RUN_FAILED": "运行失败，请重试或联系管理员。",
}

_FALLBACK_HINT = ERROR_HINTS["RUN_FAILED"]


def _safe_prefix(text: str) -> str:
    """仅提取白名单内的已知错误前缀，否则返回空串（绝不接受任意小写标识符）。"""
    match = _PREFIX_CODE_RE.match(text) or _PREFIX_ONLY_RE.match(text)
    return match.group(1) if match else ""


def _extract_code(text: str, prefix: str) -> str:
    """提取结构化错误码；只接受错误串开头的大写 CODE 或白名单前缀的固定映射，不做全文匹配。"""
    match = _PREFIX_CODE_RE.match(text) or _CODE_ONLY_RE.match(text)
    if match:
        return match.group(match.lastindex or 1)
    if prefix in PREFIX_CODE_MAP:
        return PREFIX_CODE_MAP[prefix]
    return "RUN_FAILED"


def summarize_run_error(raw: object) -> str | None:
    """把内部运行错误脱敏为「前缀:错误码:固定中文提示」；空值返回 None。

    输出永远只包含安全标识符与固定提示，绝不包含原始错误正文。
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    prefix = _safe_prefix(text)
    code = _extract_code(text, prefix)
    hint = ERROR_HINTS.get(code, _FALLBACK_HINT)
    # 未知错误码统一收敛到 RUN_FAILED，避免透出未登记的内部错误标识。
    if code not in ERROR_HINTS:
        code = "RUN_FAILED"
        hint = _FALLBACK_HINT
    if prefix:
        return f"{prefix}:{code}:{hint}"
    return f"{code}:{hint}"


_QUOTED_LITERAL_RE = re.compile(r"'[^']*'|\"[^\"]*\"|“[^”]*”|‘[^’]*’")


def sanitize_schema_feedback(message: object, max_len: int = 240) -> str:
    """为 schema 重试生成脱敏错误摘要：只保留字段定位/类型错误，剥掉引号字面量与 PII。"""
    text = str(message or "")
    # Pydantic 报错里的回显值（repr 用单引号，或自定义中文引号）一律折叠，避免把模型输出原文带回提示词。
    text = _QUOTED_LITERAL_RE.sub("'…'", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = redact_text(text, max_len=0)
    # 再叠加等长 PII 掩码（手机号/邮箱/证件号/标签型姓名），最后按预算截断。
    text = build_llm_redacted_text(text)[0]
    if max_len and len(text) > max_len:
        suffix = "…[truncated]"
        if max_len <= len(suffix):
            text = text[:max_len]
        else:
            text = text[: max_len - len(suffix)] + suffix
    return text
