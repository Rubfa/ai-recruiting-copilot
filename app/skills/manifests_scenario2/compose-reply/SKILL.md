# compose-reply（生成面试官回复）

## 用途
把**已校验**的面试计划（`validated_plan` 的 action / question_id / focus）按锁定人设风格表达成面试官回复。

## 边界（人设选项 A）
- 这是**唯一**注入人设风格块（`persona_prompt`）的 Skill；不读取评分/答案评估字段作为风格依据。
- 只改表达，不改动作/题号/评分：输出 `action`、`question_id`、`persona_id`、`persona_version` 必须与输入一致。
- 人设白名单（`personas_whitelist`）校验失败抛 `UNKNOWN_PERSONA`；回复命中内部提示词/评分标准泄露标记抛 `REPLY_LEAK_FORBIDDEN`。
- 模板：`prompts/interview_compose_reply.jinja2`（`interview_compose_reply@v0.1`）。

## 输入
`interview_id`、`turn_no`、`persona_id`、`persona_label`、`persona_version`、`persona_prompt`、`action`、`validated_plan`；可选 `question_id`、`question`、`focus`、`reply_style`、`llm_redacted_text`。

## 输出
`reply`、`tone`、`action`、`question_id`、`persona_id`、`persona_version`。
