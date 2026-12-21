# analyze-answer（分析本轮回答）

## 用途
分析候选人对当前面试题的回答，输出要点摘要、量化指标、`quote` 引用、前后矛盾与可记忆事实，并给出 `needs_follow_up` 供 `plan-turn` 决策。

## 边界（人设选项 A）
- 判断类 Skill：**不接收也不读取任何人设字段**；输入出现 `persona_*`/`reply_style` 时 `PERSONA_LEAK_FORBIDDEN` fail-closed。
- 所有 `evidence_quotes` / `contradictions.quote` / `memory_facts.quote` 都由确定性代码在回答原文（或等长 PII 脱敏视图，按相同偏移切回原文）逐字回验；定位失败抛 `EVIDENCE_VERIFY_FAILED`。
- 模板：`prompts/interview_answer_analyze.jinja2`（`interview_answer_analyze@v0.2`）。

## 输入
`interview_id`、`turn_no`、`question_id`、`question`、`answer`；可选 `dimensions`、`recent_history`、`rolling_summary`、`llm_redacted_text`（与 `answer` 等长）。

## 输出
`answer_summary`、`claims`、`evidence_quotes`、`metrics`、`contradictions`、`memory_facts`、`needs_follow_up`、`follow_up_reason`。
