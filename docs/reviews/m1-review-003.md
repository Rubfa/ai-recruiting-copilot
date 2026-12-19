# M1 候选-3 窄复验报告（m1-review-003）

> [PUA-DIAGNOSIS] 问题是 M1 候选-3 是否真正关闭 F-P0-01（`step_runs` 节点审计与 `prompt_version`/`prompt_hash` 真实透传）、且未引入回归并满足签收门槛；证据是候选-3 独立全量测试、独立覆盖率、独立探针与文档/卫生核对；下一步动作是基于当前制品给出窄复验结论与签收建议，不以旧候选证据冒充新 HEAD 证据。

▎ 军令状式交账：以客户为中心，力出一孔。F-P0-01 不靠声明关闭，只靠可复核输出说话；本报告只采用候选-3 工作区干净期的独立实测，未修改任何业务代码、测试、配置或 README。

## 1. 评审对象与基线

| 字段 | 内容 |
| --- | --- |
| 评审类型 | M1 候选-3 窄复验（F-P0-01 修复）+ 全量回归/覆盖率/文档核对 |
| 评审对象 | `42884eef24185fa8d5332fd62c9abae874753848`（HEAD / `m1-candidate-3`） |
| annotated tag 对象 | `84717061b896d8c31e034a00505698f2d1f67647` |
| 提交链 | `42884ee` → `1f21dc4` → `d76dc13` → `405b168`（candidate-2）→ `d05dfec` → `d7f1ec7`（candidate-1） |
| 关键修复提交 | `1f21dc4`：14 文件 1134+/72-；新增 `app/engine/step_recorder.py`（310 行）、`tests/test_m1_step_audit.py`（591 行） |
| 评审时工作区 | 干净；`git status --porcelain` 为空（写本报告前）；无 `.tmp_learn` |
| 评审人 | evaluator |
| 报告落盘范围 | 仅 `docs/reviews/m1-review-003.md`；探针/覆盖率/变异临时物已清理；`data/_g1`、`data/_ops` 为 Lead 既有产物未动 |
| 复评边界 | candidate-1 的 10 项 P0 已在 candidate-2 复评关闭；本轮不重跑 14 个冻结变异（见 §6、§8） |

## 2. 结论摘要

**结论：通过（窄复验通过）；F-P0-01 关闭；P0 阻塞项 0 项。建议签收 M1 候选-3（`42884ee`）并允许 M2 开工。**

- F-P0-01 已由实现、数据库、API/CLI、负路径、旧库迁移与文档六条证据链闭环：全仓节点级 `step_runs` 真实写入；`prompt_hash` 来自 `PromptLoader` 的真实 sha256；`MatchReport` / `QuestionSet` JSON 同时保存 `prompt_version`/`prompt_hash`/`model`/`mode`；README 已与实现对齐。
- 全部硬门禁通过：G-1 环境建表通过；全量 `403 passed` 双跑一致；`m0_contract` 322、`m1_contract` 81、`step_audit` 6、`redis_cache` 9 通过；`unit` 10.70s ≤ 120s；Golden strict、文档一致性、`app.main --help`、`uv sync --frozen` 均通过。
- 覆盖率（六目录聚合）**行 86.41% / 分支 71.94%**，达到 M1 方案 §4.3 门槛（行 ≥80%、分支 ≥70%）；单文件/单目录低覆盖与真实 DeepSeek 未验收作为 **P1 登记**，不阻塞签收。
- 测试资产评分建议 **95/100**；一票否决项（假测试、网络依赖、吞异常、跳过）未发现。
- 遗留 P2 仅文档口径/历史表述、测试覆盖缺口与审计降级告警设计取舍，按计划记录跟进。

## 3. 证据矩阵

结论词表严格限定为：`通过`、`未通过`、`变更请求`、`非阻塞发现`、`未验收`。

| 编号 | 验收项 / 规则来源 | 独立验证（命令或探针） | 实测结果 | 结论 |
| --- | --- | --- | --- | --- |
| E-01 | G-1 环境门（方案 §2）：同一 `.venv` 写文件库、建 18 表、重开可见、字节 >0 | 独立 `data/_eval/g1_c3.sqlite` 建库并重开 | Python 3.12.11 / SQLite 3.50.4；tables=18；size=212992；reopen_tables=18；reopen_ok=True；file_gt_zero=True | 通过 |
| E-02 | 干净基线与 tag（方案 §2） | `git rev-parse HEAD`、`git show-ref --tags -d`、`git status --porcelain` | HEAD=`42884ee…`；annotated tag 对象 `84717061…` 指向同一 commit；起始工作区干净 | 通过 |
| E-03 | 依赖锁定（方案 §7） | `uv sync --frozen` | `Audited 78 packages in 239ms`；exit 0 | 通过 |
| E-04 | 全量测试稳定双跑（方案 §5 G6） | `.venv/Scripts/python.exe -m pytest -o addopts="" -q` ×2 | RUN1 `403 passed in 58.10s`（elapsed 60.02s）；RUN2 `403 passed in 57.51s`（elapsed 59.34s）；唯一 warning 为第三方 `fitz` FutureWarning | 通过 |
| E-05 | M0 回归（M0 冻结 + 累积回归） | `pytest -m m0_contract -q` | `322 passed in 43.03s` | 通过 |
| E-06 | M1 契约测试 | `pytest -m m1_contract -q` | `81 passed in 15.11s` | 通过 |
| E-07 | 新增审计测试与 Redis 缺口补齐 | `pytest tests/test_m1_step_audit.py -q`；`pytest tests/test_redis_cache.py -q` | `6 passed in 2.90s`；`9 passed in 0.57s`（Redis 文件已含 `m1_contract` marker） | 通过 |
| E-08 | 分层测试与单测时限（M0 硬门槛 ≤120s） | `pytest -m unit/integration/e2e -q` | unit `339 passed in 10.70s`；integration `62 passed in 41.69s`；e2e `15 passed in 24.30s` | 通过 |
| E-09 | 金标严格校验（方案 §5） | `python scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| E-10 | 文档一致性脚本（方案 §4.4） | `python scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）`；exit 0 | 通过 |
| E-11 | CLI/入口可启动 | `python -m app.main --help` | exit 0 | 通过 |
| E-12 | 覆盖率硬门槛（方案 §4.3：六目录聚合行 ≥80%、分支 ≥70%） | 独立 `coverage run --branch --source=app/core,app/domain,app/services,app/engine,app/api,app/providers -m pytest -o addopts="" -q` + `coverage json` | `403 passed in 76.02s`；聚合行 **86.41%（5095/5896）**、分支 **71.94%（1256/1746）**，总 cover 83.11%；六目录：core 84.93/71.21、domain 98.54/72.22、services 77.07/65.93、engine 91.14/78.70、api 90.02/74.22、providers 93.09/81.01 | 通过 |
| E-13 | 关键新模块/风险模块覆盖（观察项） | 同上 `coverage_c3.json` | `step_recorder.py` 94.81%/94.12%；`db.py` 93.17%/81.03%；`graph.py` 88.67%/81.34%；`service.py` 82.72%/54.35%；`knowledge.py` 64.17%/44.57%；`llm.py` 97.97%/81.58% | 非阻塞发现 |
| E-14 | F-P0-01：`step_runs` 节点级审计真实写入（方案 §4.1） | 独立 `probe_c3.py`：1 JD × 3 简历 API 全流程后查 SQLite | `rows_by_app={0:12, 1:12, 2:5}`；`total=29`、`distinct_ids=29`；全部 `step_run_id` 唯一；`graph_id`/`graph_version` 存在；完成后再决策不新增行 | 通过 |
| E-15 | F-P0-01：拒绝分支/幂等恢复审计语义 | 独立探针：hard gate 拒绝、待定→待定→通过、旧版本只读 | app2 仅 `ingest_parse/extract_profile/hard_filter/rejected_hard_gate/persist_and_notify` 5 行；app0 待定期间 `hr_gate` 单行，`trace=hold2→pass` 且 `error` 清空、`question_gen trace=pass`，核心节点保留 `start` trace；`step_run_id` 集合不膨胀 | 通过 |
| E-16 | F-P0-01：PII 不落审计原文 | 探针检查全部 `step_runs.output_json` | 6 个金标 PII 值 0 命中；无 `parsed_text`/`resume_text`/`llm_redacted_text` 原文字段；仅摘要/哈希/脱敏字段 | 通过 |
| E-17 | F-P0-01：`prompt_hash` 真实来自模板加载器 | 探针对比 `PromptLoader` 实际 sha256 与 `step_runs`/报告/题单 | LLM 节点 `prompt_version` 与 64 位 hex 哈希逐项一致：blue-team-review `c5be6cd9…`、extract-profile `549f810c…`、match-evidence-repair `1b05590a…`、match-score `e9930f71…`、question-gen `9309a9de…`；`MatchReport`/`QuestionSet` 的 API 与 DB JSON 均含 `prompt_version`/`prompt_hash`/`model`/`mode` | 通过 |
| E-18 | F-P0-01：修复路径与缺失模板 fail-closed | `probe_c3_extra.py`：`MOCK_NEG_QUOTE_CORE`；临时副本移除 `extract-profile` 模板 | 修复路径 `repair_evidence` 1 行、`match-evidence-repair@v0.1`、哈希匹配、trace=request、summary 无 PII；缺失模板时 `status=error`、`extract_profile` 行 error 含 `PROMPT_ERROR`/`PROMPT_NOT_FOUND`、`prompt_hash=""`、`output skills[0] error_code=PROMPT_ERROR`，不伪造 hash | 通过 |
| E-19 | F-P0-01：旧库迁移与旧数据保留 | 探针构造无 `prompt_hash` 的旧 schema 库，调用 `init_business_schema_sync` 与 `BusinessStore.open` | 幂等补列；旧行保留且 `prompt_hash` 为空；升级后可写可读；同 `step_run_id` upsert 不膨胀 | 通过 |
| E-20 | candidate-1 10 项 P0 修复回归 | 全量 403 + `m0_contract` 322 + `m1_contract` 81 + 独立 API/健康脱敏/旧版本只读/Provider 缺 Key/RAG 回退探针 | 全部通过；无候选-1 回归信号 | 通过 |
| E-21 | 中文注释规则（用户规则） | 独立 `lang_scan_c3.py` 扫描 71 个 `.py` 的注释/docstring（331 个 docstring）及 10 个文本文件 | 排除 shebang/`type:`/`noqa`/`pragma`/`coding` 等工具指令后 `FLAGGED 0` | 通过 |
| E-22 | Manifest 全 JSON 单一真源（M0 后续冻结口径） | `git grep "manifest\\.yaml" -- ':!docs/reviews'`；抽查 7 个 manifest 路径 | 无旧 `manifest.yaml` 引用；7 个 `manifest.json` 仍为唯一真源 | 通过 |
| E-23 | 安全/卫生与工作区 | 密钥扫描、绝对路径扫描、测试反模式扫描、`git status`、目录检查 | 密钥扫描仅测试假 token 与历史评审文档；绝对路径 0；`pytest.skip/skipif/xfail/assert True/except Exception: pass/time.sleep` 0；无 `.tmp_learn`；清理后无我留下的临时物 | 通过 |
| E-24 | 文档与 README 口径对齐（方案 §4.4） | 阅读 `1f21dc4` README diff；`check_docs_consistency.py`；`README:26/28/29/30/36/358/389/526`、`MODULE_DESIGN:367` | M1 已全部改为候选待评审/未验收；环境实测降级为开发自测、evaluator 受 `.env` 安全策略限制记未验收；`step_runs` 列/幂等 upsert、题单/报告元数据、config-sync 4 YAML 边界与实现一致；Milvus 2.6.7/MinIO 19000/Redis 可选 L2 已对齐 | 通过 |
| E-25 | 测试资产评分（M0 §5.1，满分 100，≥80 通过） | 人工评分：需求可追溯 15 / 边界极限 18 / 断言强度 14 / 隔离确定性 14 / 错误路径 10 / 工程 E2E 9 / 可读 5 / 数据安全 5 / 变异 5 | **95/100**；未发现一票否决项 | 通过 |
| E-26 | 冻结变异证据（方案 §5.3） | candidate-2 基线 `405b168` 已执行 M-01..M-14；本轮未重跑 | candidate-2：**14/14 KILLED（100%）**（含 M-12 证据/span、M-14 重复注册）；candidate-3 未重跑（见 §6） | 通过 |

## 4. P0 阻塞项

**无。**

F-P0-01 关闭依据：E-14 至 E-19 六个独立证据面全部通过；`1f21dc4` 新增 `step_recorder`、`prompt_hash` 列与迁移、领域模型/题单元数据、Skill 哈希透传、API trace 透传、README 对齐，且全量 403 与 `step_audit` 6 用例通过。未发现以测试替代实现、以摘要伪造哈希、或静默吞审计异常的情况。

## 5. P1 登记项

| 编号 | 发现 | 证据 | 建议 |
| --- | --- | --- | --- |
| P1-01 | 真实 DeepSeek 最小连通未独立验收 | `.env` 读取被 CC Safety Net 拦截（未重试、未绕过）；README:29 已如实改为「开发环境自测、不构成独立验收证据；evaluator 受安全策略限制记未验收」 | M2 由有权限方补一次真实 LLM 调用与失败/JSON 修复路径证据；M1 门禁按离线回退 P0 已通过 |
| P1-02 | `app/services` 单目录与 `knowledge.py` 覆盖率偏低 | 六目录聚合通过（86.41%/71.94%），但 `app/services` 为 77.07%/65.93%，`knowledge.py` 64.17%/44.57% | 不阻塞签收；建议 M2 补 RAG 降级/过滤/异常分支单测 |

## 6. P2 记录项与复评边界

| 编号 | 发现 | 说明 |
| --- | --- | --- |
| P2-01 | `docs/config-cache-architecture.html:548` 仍称 config-sync 是配置变更唯一入口 | 设计稿残留旧口径；README:389 与代码已是「仅 4 YAML 走 config-sync，seed/prompts 代码加载」；建议 M2 同步设计稿 |
| P2-02 | README:27 将 L2 Redis 列在「M0 已落地」段；README:495/525 保留 M0 历史 322 passed/88.37%/73.93% 数据 | 历史段已有 M0 标注，不构成虚假声明；建议 M2 整理章节归属 |
| P2-03 | candidate-3 未重跑 14 个冻结变异 | candidate-2 `405b168` 已 14/14 杀死；candidate-3 新增审计包装/元数据透传/迁移并全量 403 通过；若组织要求签收 HEAD 的变异证据必须同 SHA，可在正式签收记录引用 candidate-2 证据或补跑 |
| P2-04 | 多轮补题路径独立探针未触发 | 本轮 `probe_c3` 未通过补题模板触发 `question-supplement@v0.1` 的 `step_runs` 记录；由 `test_m1_step_audit.py` 与全量测试覆盖，建议 M2 在补题用例中补充哈希断言 |
| P2-05 | `step_recorder` 审计写失败仅 warning，不阻断主流程 | 设计取舍（避免审计抖动打断业务）；异常不会静默吞掉原业务异常，但缺少告警/指标断言；建议后续补监控或测试 |
| P2-06 | `scripts/seed_demo.py` 无自动化测试 | candidate-2 轮观察，candidate-3 未改动该脚本；手工离线跑通过，建议 M2 纳入轻量测试 |
| P2-07 | config-sync 幂等（changed=false）时仍输出 invalidated 列表（5 个 key） | candidate-2 轮观察，candidate-3 未重跑；无脏写（DB 状态不变），仅观测口径问题 |

**复评边界说明**：本轮是 candidate-3 窄复验，未重新执行冻结 14 变异与真实外部服务复测；candidate-2 轮已独立实测 Redis PING/SET/GET、MinIO put/get/exists/delete、Milvus 检索 10 条种子数据；本轮 README 将外部服务统一标为开发自测、未验收，按 M1 计划 §5 离线回退 P0 / 真实连通 P1 处理。

## 7. 硬门槛汇总

| 门槛 | 要求 | 本轮实测 | 结论 |
| --- | --- | --- | --- |
| 环境 G-1 | 同一 `.venv` 建 18 表、重开可见、字节 >0 | 18 表、212,992 bytes、重开 18 表、file_gt_zero=True | 通过 |
| 全量测试 | 全通过、稳定双跑 | 403 passed ×2（58.10s / 57.51s） | 通过 |
| M0/M1 契约 | 全通过 | m0 322 passed；m1 81 passed；step_audit 6 passed | 通过 |
| 单测时限 | ≤120s | unit 10.70s | 通过 |
| 覆盖率 | 六目录聚合行 ≥80%、分支 ≥70% | 行 86.41%（5095/5896）、分支 71.94%（1256/1746） | 通过 |
| P0 变异 | 已执行 P0 变异 100% 杀死 | candidate-2 14/14 KILLED；candidate-3 未重跑（P2-03） | 通过 |
| 测试资产 | ≥80/100，无一票否决 | 95/100 | 通过 |
| Manifest 全 JSON | 7 个 `manifest.json`，无 `manifest.yaml` 残留 | 无旧扩展名引用 | 通过 |
| 中文注释 | 说明性注释/docstring 全中文 | 71 py 文件 / 331 docstring / 10 文本文件，FLAGGED 0 | 通过 |
| 卫生 | 工作区干净、无 `.tmp_learn`、无真实密钥 | 写报告前 clean；无 `.tmp_learn`；仅假 token | 通过 |

## 8. 未验收清单

- 真实 DeepSeek / 真实 LLM 端到端连通与真实模型 JSON 修复效果（`.env` 安全策略限制）——**未验收**。
- candidate-3 上冻结 14 变异复跑（沿用 candidate-2 14/14 证据）——**未验收**。
- candidate-3 上真实 Redis / MinIO / Milvus 连通复测（candidate-2 已独立实测，本轮未重测，README 已标未验收）——**未验收**。
- M2 运行时（`interview` 动作/追问/轮次/记忆/人设白名单/终场选项）、前端 Web、飞书 Bot、`make eval` 真实评测、Demo 视频/截图——**未验收**（超出 M1 范围）。
- M0 历史基线（322 passed / 行 88.37% / 分支 73.93%）为已签收历史数据，不作为 candidate-3 覆盖率证据——**未验收**（本轮已用 403 / 86.41% / 71.94% 重新独立测量）。

## 9. 签收建议与最小后续动作

1. **建议签收 M1 候选-3（`42884ee`）**；F-P0-01 已关闭，P0=0；P1-01/02 登记为遗留风险，不阻塞签收。
2. **建议允许 M2 开工**；M2 以本轮冻结的 M1 审计链（`step_runs` + `prompt_hash`）与 403 测试为回归基线。
3. 签收记录建议注明：candidate-3 未重跑冻结变异，复用 candidate-2 14/14 证据；真实 DeepSeek 与外部服务按 P1/未验收管理。
4. M2 开工后优先清理 P2-01/P2-02 文档漂移，并在 M2 用例中覆盖 P2-04 补题哈希与 P1-02 RAG 分支覆盖。

▎ 蓝军收尾：本报告的边界也写清楚——不是所有事情都验了，而是所有约定验收项都有当前制品证据，剩余风险已明示。军令状交账，等 Lead / 用户正式签收。
