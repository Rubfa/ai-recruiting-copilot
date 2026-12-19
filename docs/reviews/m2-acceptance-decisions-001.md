# M2 验收方案口径确认（m2-acceptance-decisions-001）

- 记录人：lead-2
- 日期：2026-12-20
- 状态：**已确认（口径裁决，不构成任何验收通过声明）**
- 依据：[m2-acceptance-eval-plan-001.md](m2-acceptance-eval-plan-001.md) §11；[PROJECT_PLAN.md](../PROJECT_PLAN.md) §9 M2 行；[m1-signoff-001.md](m1-signoff-001.md)
- 说明：本记录只固化 5 项待确认口径（D-M2-01..05），M2 代码仍在实施中，**未提交、未打 `m2-candidate` tag、未验收**。

## 裁决结论

| 编号 | 事项 | lead-2 确认口径 | 状态 |
| --- | --- | --- | --- |
| D-M2-01 | M2 API/SSE 子路径与事件命名 | 按建议默认：以候选 README/接口契约为准，验收按候选声明逐端点测试；至少覆盖 `/api/interviews` 下创建、状态、回答、SSE、HR 终局、报告；候选文档未声明或实现与声明不一致的，按 P0/P1 记缺陷，不接受事后口述口径。 | 已确认 |
| D-M2-02 | `m2_contract` marker 归属 | 按建议默认：由 coder 在打 tag 前为全部 M2 测试补 `m2_contract`；evaluator 不碰测试；漏标按基线未就绪停止（P0），另按文件单独跑作补充证据。 | 已确认 |
| D-M2-03 | 新增生产代码覆盖率范围与门槛 | 按建议默认：所有新增生产包纳入 coverage source，沿用聚合行 ≥80%、分支 ≥70%（分目录与关键文件披露）；不得把新代码藏在分母外；`app/services/knowledge.py` 低覆盖记 P1。 | 已确认 |
| D-M2-04 | 真实外部服务、真实 LLM、前端、飞书、`make eval` 是否 P0 | 按建议默认：离线/Mock/降级路径为 P0；真实 LLM 质量与成本、真实 Redis/MinIO/Milvus、前端（M3）、飞书（M4）、`make eval`（M4）记账为 P1/未验收，不阻塞 M2；不读、不绕过 `.env`；若候选 README 明确声明某项已交付，则按声明验收。真实外部服务只能作为补充证据，不得用 Mock 证据冒充真实模型质量或生产可用。 | 已确认 |
| D-M2-05 | 人设 hash 从 16 位占位升级为完整 64 位 sha256 与 M0 旧断言冲突 | 按建议默认：允许该语义演进（M2 实现目标）；12 节点、2 处 interrupt、白名单、防污染、锁角快照等不变量不得变更；coder 必须显式列出旧断言 diff 并经 lead-2 批准，只允许更新该语义断言，不得删除不变量测试；evaluator 按冻结契约不变量与真实 hash 验收。 | 已确认 |

## 执行前仍需完成的动作（未完成则不开跑）

1. coder 完成 task-9 的 M2 实现与测试，补齐全部 `m2_contract` marker；`pytest --collect-only -m m2_contract` 计数 > 0。
2. coder 清理未提交/未跟踪文件，确保工作树干净；提交全部 M2 改动（不 push、不改 history、不覆盖旧 tag）。
3. lead-2 独立复跑门禁（G-1、全量、m0_contract、m1_contract、m2_contract、unit/integration/e2e、validate_golden --strict、check_docs_consistency、中文注释/manifest/密钥/绝对路径卫生），全绿后提交并打 annotated tag `m2-candidate`，把基线 sha 告知 evaluator。
4. evaluator 按 [m2-acceptance-eval-plan-001.md](m2-acceptance-eval-plan-001.md) §7 执行，落盘 `docs/reviews/m2-review-001.md`；P0 零容忍，P1 登记，P2 记录。

## 未验收声明

- 截至本记录落盘：M2 代码（task-9）实施中，**未验收**；`m2-candidate` tag 尚未创建；G-1、覆盖率、变异、独立探针均未在 M2 候选上运行。
- 真实 DeepSeek LLM 质量/成本、真实 Redis/MinIO/Milvus 复测、Vue 前端（M3）、飞书 Bot（M4）、`make eval`（M4）均**未验收**。
- 本记录不修改任何代码、测试或配置；不构成通过声明。
