# AI 招聘助手 · Agent 团队协作说明

> 更新时间：2026-12-21 01:30（Asia/Shanghai）
> 适用仓库：`D:\PythonProject\AI_ meeting`（`ai-recruiting-copilot`）
> 说明：本文记录当前实际在用的 Agent 分工、执行流程、证据与签收规则；历史评审证据仍以 `docs/reviews/` 为准，项目级测试与隐私口径以仓库根 `AGENTS.md` 为准。

## 1. 当前 Agent 阵容

| 角色 | 当前 Agent | 状态 | 写域 | 主要职责 |
| --- | --- | --- | --- | --- |
| 主控 Lead | `lead` | 运行中 | 只读/派单/最终交付 | 对用户负责；决定范围、优先级与最终裁决；创建/停用 Agent（当前 teammate 名额已满 8）；最终向用户交账；不直接承担实现 |
| 日常 Lead | `lead-3` | 运行中（独立子代理） | 任务分发、方案讨论、审核门禁证据、签收文档与标签 | 接替 `lead-2` 的日常推进；不亲自跑全量测试，全部门禁/探针/archive/E2E 派给 `tester`；审核原始证据与 diff |
| 专职测试 | `tester` | 运行中（独立子代理） | 仅测试执行与仓库内临时目录（用后清理） | 执行全量/四契约/定向/golden/check_docs/compileall/typecheck/build/E2E/干净 archive/负例探针/真实 `.env` 隔离复测；不改业务代码、测试、配置、docs，不 commit/push/tag |
| 实现负责人 | `coder-3` | 运行中 | 业务代码、Prompt、测试、前端、准备提交的文档 | 当前负责真实模式 P0 `RESUME_EVIDENCE_SCHEMA_INVALID` 修复；自测后提交候选 commit；不自行打标/签收/推送 |
| 独立评估/蓝军 | `evaluator-2` | 待命（按候选唤醒） | 仅 `docs/reviews/**` 与临时探针（用后清理） | 独立复跑、负向探针、边界测试、代码评审、真实 `.env` 复测；不修改业务代码/测试/配置/README；不代签收 |
| 测试卫生修复 | `audit-fixer` | 待命（已完成候选 1） | `tests/`、`web/e2e/` 测试卫生范围 | 已完成 `bfcae29` 测试卫生 P0 止血；不做大重构；后续仅按新派单工作 |
| 退役/历史成员 | `lead-2`、`evaluator`、`coder`、`coder-2`、`evaluator-fresh` | 已停用/仅保留历史 | — | `lead-2` 已交接并转只读退出；其余上下文轮换或阶段性任务结束；不再接收新任务；历史报告见 `docs/reviews/` |

补充说明：
- 当前只有 `lead` 可以创建/停用 teammate；`lead-2`、`evaluator-2`、`coder-3` 等 teammate 无 spawn 权限，需要新 Agent 时向 `lead` 提请求。
- `lead-2` 是主控 Lead 的日常执行代理，但关键裁决（是否接受 P1/P2 风险、是否改变范围、是否推送）仍由 `lead` 汇总用户意见后拍板。
- 项目没有单独前端开发 Agent；前端改动由当前实现负责人（`coder-3`）在业务候选范围内完成，验收时由 `evaluator-2` 用真实浏览器 E2E/截图独立复核。

## 2. 权责分离

团队按“行动、独立复核、门禁与签收、用户验收”分权，避免自己写代码又自己签通过：

1. **实现建议权（`coder-3` / `audit-fixer`）**：改代码、补测试、自测；提交候选 commit；提供命令与输出摘要；不得把自己的候选标为已验收，不得修改验收标准来换取通过。
2. **门禁与签收权（`lead-3`，接替 `lead-2`）**：将独立门禁/探针/干净 archive/E2E/真实复测派给 `tester` 执行，审核其原始证据与交付 diff；核对工作树与提交范围；打 `*-candidate-N` 附注标签；评审通过后写签收文档并打 `*-accepted` 附注标签。`lead-3` 不改业务代码替候选“过门”，不亲自代替 `tester` 跑全量门禁。
3. **独立评审权（`evaluator-2`）**：独立复跑测试、真实 `.env` 端到端复测、负向/边界探针与代码审查；产出 `docs/reviews/*-review-*.md`；给出通过/未通过/变更请求/非阻塞发现/未验收结论；不修改实现或测试来让结果变绿。
4. **最终验收权（用户 / Lead 汇总）**：用户决定是否验收当前运行版本、是否推进 M4；Lead 汇总结果并对用户交账，不把内部签收包装成用户已验收。

## 3. 标准执行流程

```text
用户需求 / 缺陷反馈
  → Lead 定范围、优先级与验收口径；lead-3 建任务/派单（需要新 Agent 时向 Lead 申请）
  → （方案阶段）evaluator-2 只读评估，Lead/lead-3 裁决冻结口径
  → 实现 Agent 编码 + 自测，提交候选 commit（不 amend 旧候选、不移动旧 tag）
  → tester 独立门禁复跑 + lead-3 审核原始证据/diff/工作树，打 <阶段>-candidate-N 附注标签
  → evaluator-2 独立复评（窄复评/全量抽样/独立探针/真实环境复测），落盘 review 文档
      ├─ 有 P0 或 P1：不通过/变更请求 → 新候选 commit → 重新门禁与复评
      └─ P0=0 且 P1=0（P2 仅登记）：通过
  → lead-3 归档报告 + 写签收文档 + 更新 README/PROJECT_PLAN/计划口径 + 打 <阶段>-accepted 附注标签
  → 功能/修复提交后直接 git push 到 GitHub（无需逐次请示；推送前确认无未提交 WIP/密钥/PII/本地数据；禁止 force push）
  → Lead 向用户交账；需要用户运行验收时给出真实环境启动方式与验收清单
```

关键规则：
- **每次修复都是新 commit**：不 `amend` 已发布的候选；不移动旧 tag；旧候选保留作为审计证据。
- **候选/签收标签分开**：`*-candidate-N` 指向被评候选代码；`*-accepted` 指向包含签收文档的状态提交（如无额外代码，通常在被评候选之后的文档 commit）。
- **P0/P1/P2 分级**：P0 是阻断性缺陷/契约破坏；P1 是重要缺陷或验收声明不成立；P2 是非阻塞改进项，必须登记并说明是否后续处理。P0 未清零或 P1 未关闭的候选不签收。
- **评审顺序**：先门禁，再独立复评，再签收；禁止实现者自评通过或跳过门禁直接签收。
- **冻结与解冻**：候选封标后实现 Agent 停止改工作树；需要并行处理其他事项时，Lead 指定隔离分支/worktree 或明确解冻窗口，避免基线移动导致评审污染。

## 4. 证据与报告口径

- **证据矩阵**：结论只用五类词——`通过`、`未通过`、`变更请求`、`非阻塞发现`、`未验收`；每条必须带规则来源、对应文件/产物、验证方式、实际观察。
- **不虚报完成**：没有运行输出就不写“已通过”；未执行/未覆盖项写“未验收”，不得用单次抽查包装成完整验收。
- **真实与 Mock 分开**：面向用户的测试/演示/验收一律使用真实端到端链路 + 真实 `.env` 服务（按当次环境实际可用性）；Mock 仅用于自动化契约/回归测试，并在报告中明确标注“Mock 契约测试”与“真实端到端验收”的区别。
- **真实运行边界**：真实简历/PII 仅留本地，不提交、不打印；报告脱敏；`.env` 与 API Key 不读取、不打印、不写入代码/文档/日志/提交；evaluator 不绕过凭据围栏。
- **工程口径**：中文注释与中文 docstring；Skill manifest 一律 JSON；改动走候选 commit + 独立复评；功能/修复提交后直接 `git push` 到 GitHub，不再逐次等待用户授权（推送前确认无未提交 WIP、无密钥/PII/本地数据，禁止 force push；推送不等于验收）；不触碰旧 tag；不擅自重启/停止用户 8000 服务；不修改 `.env` 或 `.env.example` 来绕过配置问题。

## 5. 当前任务与状态（截至 2026-12-21 01:30）

### 已完成/已签收
- **M0–M2**：已签收。
- **M3**：内部签收，当前用户验收代码基线 `8e1d3be`（`m3-fix-accepted` 标签）；RAG 真实 BGE-M3、fresh-eval 修复批次均已完成独立复评与签收。
- **简历证据 v2**：S1/S2/S3 已签收；`evidence-audit` 摘出同步链路已签收（代码基线 `dff660c`，标签 `evidence-v2-audit-extract-accepted`）。
- **测试卫生（audit hygiene）**：候选 `bfcae29` 独立复评 **通过（P0=0 / P1=0 / P2=2 非阻塞）**，报告已归档 `fd02492`；签收文档与 README 状态由 lead-3 在 `c6b63e7` 之上 docs-only 提交，并打 `evidence-v2-audit-hygiene-accepted` 标签。

### 进行中
- **真实模式 P0 阻断（候选 `c6b63e7`）**：用户在 `mode=real` 下两条筛选任务 `app-88bf58ee`、`app-c6d4d281` 状态 `error`，错误 `resume_extract_failed:RESUME_EVIDENCE_SCHEMA_INVALID`。根因是真实模型把 `list[str]` 字段返回为字符串/`null`，模板 Schema 类型声明不足且 prompt 未明确数组格式；Mock 数组固定值未暴露该问题。`coder-3` 已提交候选 `c6b63e7`（父 `fd02492`，21 files +1369/-93，模板字节未变），实现 prompt v0.2 + typed schema、可选数组无损归一、仅 schema 错误重试 ≤1、两轮 token 累加、脱敏错误摘要透传 API/前端、`resume-extract@v0.2` / Skill 1.0.1、前端 health mode 展示，并新增 13 个 P0 测试函数。`tester` 独立门禁 8/8 通过（全量 699、四契约、干净 archive 全量 699、E2E 10、真实 `.env` 隔离复测 81s/awaiting_hr、P0=0/P1=0/P2=2）；`lead-3` 正在复核并封标。
- **下一步链路**：`lead-3` 打 `evidence-v2-real-schema-candidate-1` → `evaluator-2` 窄复评 + 真实 `.env` 端到端复测 → 通过后签收 → 恢复用户真实模式验收。
- **P2 待修**：题卡“必答题=985 院校本科…”实际是 `q.must_have_refs`（JD 必答项覆盖标签）被机械挂到技术题；学历资格应由 `hard_filter` 核验。已登记 backlog，P0 封标后单独小候选修（覆盖池排除 non-interviewable must-have 或 UI/提示改为“JD 必答项覆盖”并加说明/语义校验）。
- **延后项**：evidence 校验职责统一重构、S4 单份真实简历抽查（需用户提供简历与 JD 路径）、M4 飞书 Bot/评测飞轮（按用户此前指令暂缓）、推送本地提交到 GitHub（待用户明确指令）。

### 明确未验收
真实 LLM 全链路稳定性（当前正在修复 P0）、飞书 Bot、M4 校准看板/评测数字、生产部署/压测、Demo 录屏、真实用户可用性、统计指标与 6–8 份人工标注等，均仍为未验收。

## 6. 协作与写入规则

- **共享工作区**：所有 Agent 共享同一文件系统；改文件前确认当前是否处于冻结/候选封标窗口；不碰其他 Agent 正在改的同一文件。
- **写域边界**：`coder-3` 只改实现/测试/前端相关文件；`evaluator-2` 只写 `docs/reviews/**`；`tester` 仅测试执行与仓库内临时目录（用后清理，不改业务/测试/配置/docs、不 commit/push/tag）；`lead-3` 负责任务派单、审核门禁证据、评审归档、签收与状态文档（docs-only commit）；临时探针放仓库内自建目录并清理。
- **提交纪律**：候选提交只含本任务改动；签收/归档提交只 `git add` 明确列出的文件，禁止 `git add -A`；不把其他 Agent 的 WIP 带入签收提交；提交前核对 `git status`，提交后回报 commit hash、改动文件、原始命令输出摘要、未验收项与阻塞。
- **沟通机制**：日常用 `send_message` 汇报/派单；重要裁决写入 `docs/reviews/` 或任务说明；`lead-3` 统一对接 `coder-3`、`tester` 与 `evaluator-2`（子代理需由主控 Lead 转发/触达），`lead` 对用户统一交账。
- **冲突处理**：发现基线移动、工作树污染、候选/标签不一致时立即停手报告 Lead，不强行继续测试；旧 tag 绝不移动，必要时重打新候选并重新复评。
- **用户指令优先级**：用户当次更具体的指令高于本文件和 `AGENTS.md`；本文件与 `AGENTS.md` 冲突时，以 `AGENTS.md` 的测试/隐私口径为准。

## 7. 文档索引

| 文档 | 用途 |
| --- | --- |
| `AGENTS.md` | 项目级 Agent 规则（真实测试/验收口径、隐私与工程约束） |
| `README.md` | 当前状态、启动方式、验收清单与功能/未验收边界 |
| `docs/reviews/*-review-*.md` | 独立复评报告（证据矩阵、P0/P1/P2、未验收边界） |
| `docs/reviews/*-signoff-*.md` | 里程碑/阶段签收记录 |
| `docs/reviews/*plan*.md` | 验收/实施方案与裁决口径 |
