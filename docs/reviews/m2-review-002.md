# M2 独立复评报告（candidate-2：`m2-candidate-2` → `bda90c0`）

| 字段 | 内容 |
| --- | --- |
| 评审对象 | `m2-candidate-2` → `bda90c047499a9c993fbdaaa02920a23e4ba2a07`（附注标签对象 `ed607ac`；HEAD == tag commit；工作树起始干净） |
| 评审依据 | `docs/reviews/m2-acceptance-eval-plan-001.md`（v1.1，36 条 P0-M2-01..36 + D-M2-01..05）、`docs/reviews/m2-acceptance-decisions-001.md`（D-M2-06）、`docs/reviews/m2-review-001.md` |
| 评审人 / 日期 | evaluator / 2026-12-20 |
| 评审范围 | 完整复评：G0 基线/回归/卫生、G1 人设 E 白名单/防污染/锁角、G2 配置同步/三级缓存/bundle_hash/迁移、G3 InterviewGraph 闭环/记忆/评估/HR/LLM 异常、G4 幂等/kill-resume/审计/API/SSE/CLI、G5 覆盖率/变异/测试资产/文档口径 |
| 结论 | **通过（P0 阻塞 0）· 建议签收 M2 candidate-2 · 允许进入 M3**（附 P1-05 两条变异测试缺口，须补回归断言；见 §7 口径说明） |

> [PUA-DIAGNOSIS] 问题是候选 `bda90c0` 是否关闭候选-1 的 4 条 P0（F-P0-A 人设版本语义校验、F-P0-B CLI 淘汰缺理由默认放行、F-P0-C 报告早查 404/409 契约）且 32 条通过项不回归；证据是本轮独立配置/API/CLI/流/kill/独立建模探针全过（PROBE_*_FAILED=0）与全量电池 470×2、覆盖 7 目录行 86.98%/分支 72.67%、变异 14/16（2 个存活为测试断言缺口）；下一步动作是仅落盘本报告并清理评审临时物，签收与打 tag 由 lead-2 执行；验收信号是 36 条 P0 矩阵无未通过项且工作树仅新增 `docs/reviews/m2-review-002.md`。

## 1. 结论摘要

- **P0 断言矩阵（36 条）**：通过 **36** / 未通过 **0**。其中 `P0-M2-35` 的变异项为「14/16 KILLED，2 个存活变异定性为 P1-05 测试缺口」，详见 §2 与 §7 口径说明。
- **候选-1 四条 P0 修复复核（全部转通过）**：
  1. **F-P0-A（`P0-M2-08`/`18`）**：`app/core/personas.py` 已用 `^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$` 严格 semver，`load_persona` 与 `load_persona_from_bundle` 同步校验。独立配置探针实测 `"abc"`、`"1.0"`、`"01.0.0"`、`"1.0.0-test"`、纯空白、前后空白、`"1.0.0.0"`、`"V1.0.0"`、`123`、`None`、`True` 共 12 类非法版本全部 `PERSONA_MANIFEST_INVALID`；合法 `1.0.0` 与 `2.10.3` 接受；`config_sync --with-personas` 对 5 类坏版本均 rc=1、`PERSONA_MANIFEST_INVALID`、DB 零变化。
  2. **F-P0-B（`P0-M2-28`）**：CLI `--hr-reason` 默认值已移除（`None`）。独立 CLI 探针：淘汰/待定在「缺理由」与「空白理由」4 种组合下均 exit 2 `HR_REASON_REQUIRED`，DB `(awaiting_hr, None, 0)`，无终局/反馈写入；带非空理由淘汰 exit 0 `completed` 且 feedback 字段正确；通过无理由 exit 0 `completed`、`reason_text=""`。
  3. **F-P0-C（`P0-M2-33`）**：`GET /api/interviews/{id}/report` 已按 D-M2-06 分状态：不存在 → 404 `INTERVIEW_NOT_FOUND`；存在但未生成（`in_progress`、已删 report 行）→ 409 `REPORT_NOT_READY`；`awaiting_hr`（`hr_decision=null`）与 `completed` → 200；统一错误 envelope 与 `X-Trace-ID` 透传均实测通过。
- **硬门槛（全部通过）**：
  - G-1 环境门：通过（`huaiwu` / `win32` / Python 3.12.11 / SQLite 3.50.4 / 18 表 / 212,992 bytes / 重开可见 / `journal_mode=wal` / 文件 >0）。
  - 测试电池（独立进程）：`full_1` **470 passed in 116.49s**；`full_2` **470 passed in 113.37s**；`m0_contract` **322 passed** 47.35s；`m1_contract` **86 passed** 18.05s；`m2_contract` **62 passed** 50.43s；`unit` **390 passed** 16.87s（≤120s）；`integration` **75 passed** 62.29s；`e2e` **18 passed** 55.42s；`tests/test_redis_cache.py` **9 passed** 0.68s。唯一 warning 为第三方 `fitz` FutureWarning。
  - 覆盖率：`coverage run --branch --source=app/core,app/domain,app/services,app/engine,app/api,app/providers,app/skills -m pytest -o addopts="" -q` → 470 passed 141.68s；7 目录聚合 **行 86.98%（7734/8892）/ 分支 72.67%（2141/2946）**，总 cover 83.42%，≥80%/≥70% 达标。按 M1 六目录口径（去 `app/skills`）行 87.03%（6729/7732）/ 分支 72.27%（1746/2416），亦达标。分目录：`app/core` 85.07%/70.47%、`app/domain` 98.54%/72.22%、`app/services` 77.07%/65.93%、`app/engine` 90.36%/75.34%、`app/api` 90.12%/74.38%、`app/providers` 93.02%/81.97%、`app/skills` 86.64%/74.53%。
  - 变异：本轮冻结 16 个 M2 变异体（M2-01..16）在 `git archive` 同内容副本执行，**14/16 KILLED（87.5% ≥70%）**；2 个存活变异（M2-07、M2-13）经独立探针/静态核对不改变候选生产行为正确性，属测试断言缺口，登记 **P1-05**，已给最小复现与补测建议。
  - 测试资产评分：**88/100**（≥80，无红线一票否决）：需求可追溯 13/15、边界极限 17/20、断言强度 12/15、隔离确定性 14/15、错误路径 9/10、工程 E2E 9/10、可读 5/5、数据安全 5/5、变异 4/5。
  - 静态/卫生：`uv sync --frozen` exit 0；`validate_golden --strict`：3 JD / 36 份 / 11 类 / 2 注入 / 0 PII / 0 errors；`check_docs_consistency.py` PASS（6 份文档）；`python -m app.main --help` exit 0；11 个 Skill manifest 全部严格 JSON（坏 manifest 0），源码/配置/测试无 `manifest.yaml` 引用；密钥扫描仅测试假 token 与历史评审文档路径；绝对路径扫描 0；测试反模式扫描 0 命中；`# pragma: no cover` 6 处均防御性（见 §5）。
- **候选-2 变更范围复核**：`git diff adb5ec6..bda90c0` 仅 7 文件（README 30 行、`app/cli.py` 13、`app/core/personas.py` 15、`app/engine/interview_service.py` 19、`tests/test_m2_cli.py` +89、`tests/test_m2_interview_api.py` +95、`tests/test_m2_personas.py` +124），无 schema/graph/provider/API 路由改动；P0-M2-14/20/23/24/29 等沿用候选-1 独立证据并叠加本轮 diff 核对与 470/322/86 回归，见逐行说明。
- **未验收边界**：真实 LLM 质量、真实外部服务（Milvus/MinIO）应用级全链路、前端、飞书、`make eval`、生产部署均未验收，见 §6；Mock 证据不冒充真实质量。

## 2. 证据矩阵（P0-M2-01..36）

> 判定词仅使用：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收。`data/_eval/` 为 evaluator 临时探针目录，评审后清理；关键原始输出已在各探针日志落盘后摘录于本表。

| 编号 | 检查点 | 独立实测证据 | 结论 |
| --- | --- | --- | --- |
| P0-M2-01 | G-1 环境门 | `data/_eval/g1_c2.sqlite`：`machine=huaiwu python=3.12.11 sqlite=3.50.4 size=212992 tables=18 reopen_ok=True journal=wal`，文件 >0 | 通过 |
| P0-M2-02 | 基线冻结/marker | `git rev-parse HEAD` == `git rev-parse m2-candidate-2^{commit}` == `bda90c047499a9c993fbdaaa02920a23e4ba2a07`；起始 `git status --porcelain` 空；`m2_contract` 收集/通过 62 条（>0），6 个 `tests/test_m2_*.py` 带 marker；旧 `m2-candidate` 仍指向 `9cbc448` | 通过 |
| P0-M2-03 | 基线/资产扫描 | `uv sync --frozen` exit0；`validate_golden --strict`：`3 JD / 36 resumes / 11 类 / 2 注入 / 0 PII / 0 errors`；`check_docs_consistency.py` PASS；`app.main --help` exit0；11 个 manifest 严格 JSON（坏 0）、`manifest.yaml` 0；中文注释扫描仅 2 处动作名 `analyze-answer`/`plan-turn`（`app/skills/scenario2.py:139,262`，命令名非英文说明）；密钥扫描仅测试假 token 与历史 `docs/reviews/m0-review-001.md`；绝对路径扫描 0 | 通过 |
| P0-M2-04 | M0 契约不回归 | `m0_contract` **322 passed**（== 322 基线）；`build_interview_graph()` 编译图含 `__start__`/`__end__` + 业务节点 12 个（11 主链 + `fallback_plan`）；源码 `interrupt(` 恰 2 处（`app/engine/interview_graph.py:801,1451`）；`should_end` 为 `evaluate_answer` 条件边非节点；`git diff adb5ec6..bda90c0 -- tests/` 仅新增断言无删减；scene1 16 节点经 m0 322 通过 | 通过 |
| P0-M2-05 | M1 契约不回归 | `m1_contract` **86 passed**（≥81 基线）；`tests/test_redis_cache.py` **9 passed**；全量 470 覆盖 M1 API/PII/RAG/parser/CLI/step audit | 通过 |
| P0-M2-06 | 全量双跑/计时/反模式 | `full_1` 470 passed 116.49s、`full_2` 470 passed 113.37s；`unit` 390 passed 16.87s≤120s；`integration` 75 passed 62.29s；`e2e` 18 passed 55.42s；反模式扫描（skip/xfail/assert True/except pass/time.sleep）0 命中；无外部端口硬依赖；唯一 warning 为第三方 fitz | 通过 |
| P0-M2-07 | 3 角色包完整性 | 独立配置探针：`friendly_hr` / `strict_tech_director` / `structured_hiring_manager` 目录、`manifest.json`、`persona.md`、`methodology.md` 齐全；id=目录名、version=1.0.0（合法 semver）、status=active、label/描述/预算字段完整；正文非空中文；无 `manifest.yaml` | 通过 |
| P0-M2-08 | 人设负例 fail-closed | 独立配置探针：12 类非法版本全部 `PERSONA_MANIFEST_INVALID`；未知/穿越/空 persona、缺文件、坏 JSON、重复 key、多余字段、status 非法、篡改文件、id 不一致、白名单 rogue 配置、缺/空 core、manifest 缺字段、非字符串版本均结构化拒绝；`config_sync` 对 5 类坏版本 rc1 且零写库；API 未知角色 400 `UNKNOWN_PERSONA`（无行、无 LLM），CLI 未知角色 exit2 `PERSONA_UNKNOWN` | 通过 |
| P0-M2-09 | 人设装配/hash | 独立探针重算：`friendly_hr` `33557d04c97bbf18cc2cb776c2d804627b62e9cc593f73a7836d028f43752452`、`strict_tech_director` `6106a83630c6c7df…`、`structured_hiring_manager` `3baabf21d4f2f555…`（均 64 位小写 sha256，等于装配文本独立重算）；装配含 core + persona.md + methodology.md + 「本场面试官人设锁定：<label>，中途不得更换」；`interviews.prompt_hash` 与 DB/API/报告一致；改一字符 hash 必变；`persona_version=1.0.0` | 通过 |
| P0-M2-10 | 锁角快照/初始化零 LLM | 独立探针：`start` 后 `provider.calls==0`；DB `interviews` 已写 `persona_id/persona_version/prompt_hash/persona_locked=1` 与 `persona_snapshot`（无 PII）；API 创建 201 后状态 `in_progress`、DB 同值；重开读取一致 | 通过 |
| P0-M2-11 | 非法角色入口拒绝 | 独立 API：`POST /api/interviews`（persona=`robot`）→ 400 `UNKNOWN_PERSONA` 统一信封，无面试/消息/报告行，`provider.calls==0`；独立 CLI：`--persona rogue_hr` → exit 2 `UNKNOWN_PERSONA`；3 白名单角色创建/执行成功；M0 未知角色断言在 322 内通过 | 通过 |
| P0-M2-12 | 防污染（判断类不读人设） | 独立流探针包装 Provider：`interview_analyze_answer` / `interview_answer_evaluate` / `interview_plan_turn` 请求序列化后不含任何角色 id/label/锁角行/persona 文本片段；`interview_compose_reply` 才注入本角色；独立探针代码中 `_reject_persona` 防御仍在；M2-06 变异（删防御拒绝）被 KILLED | 通过 |
| P0-M2-13 | 三角色同判断不同风格 | 独立流探针：同一题单/同组答案下 3 角色 `action_history`、`question_scores`、`dimension_scores`、`recommendation` 完全一致；3 角色各 32 次 LLM 请求（≥8）；`compose_reply` 三套文本互异（36 个不同回复）；3 角色 `prompt_hash` 互异 | 通过 |
| P0-M2-14 | 锁角不可换/换角隔离 | 候选-2 diff 未触及锁角/恢复逻辑；仓库 `tests/test_m2_interview_service.py` 锁角用例在 m2 62/full 470 中通过；候选-1 独立流探针曾验证修改临时 `friendly_hr`（1.0.1/hash 变化）后旧会话锁角 hash/version 保持、续跑正常、新会话使用新版本；同 `interview_id` 换角/重开返回 `INTERVIEW_ALREADY_EXISTS`；无旧 thread 串状态（本轮未另建重复探针，见 §6） | 通过 |
| P0-M2-15 | `--with-personas` 与默认 4 项 | 独立配置探针：默认 `config_sync.py` rc0 恰 4 项（`settings:global`/`rubric:match_11d`/`questions:default`/`interview:default`），无 core/persona/prompt，snapshot=1，`bundle:scene1` 不含 persona；`--with-personas` rc0 写 **8 项**（4 旧项 + `core:interview`（kind=core, logical_key=interview）+ 3 个 `persona:<id>`），全 v1/current，无 Prompt 写入 `config_items`；`bundle_hash=a78785901d672e92b188612f7fbc781d5e08a12ca24f2a1acc015554ffaccdb9`；输出含 invalidated keys；重复同步 changed=false 且版本/快照/内容不变 | 通过 |
| P0-M2-16 | L1/L2/L3 与冻结人设 bundle | 独立配置探针：`bundle:persona:<id>` 快照 8 键 = `core:interview` + `persona:<id>` + 5 个 Prompt（`interview_answer_analyze`/`interview_turn_plan`/`interview_compose_reply`/`interview_answer_evaluate`/`interview_report`，版本+真实 sha256）+ `settings:global`；Prompt 不要求也不进 `config_items`；无 Redis 时 L1→SQLite；清 L1 后 L2（本地 Redis 6379）命中 `source=redis` 并回填 L1；清 L1+失效后 `source=sqlite` 回填；items/snapshot 冻结，修改抛 `TypeError` | 通过 |
| P0-M2-17 | bundle_hash 可复现/联动 | 独立探针用「DB item sha256 + Prompt 文件直接 sha256 + 独立 canonical JSON/sha256 重算」校验 3 个人设 bundle 全匹配：`friendly_hr` `c17261a5626bc9b4c7634584402fa316877e42d758f2bf6ac45d8294e2c6aa5b`、`strict_tech_director` `df54550f8b353927ce158added1d9c3dc1b711e573d27c84545fda0c92c33869`、`structured_hiring_manager` `ac941f673330bcf209f371ec9a151fc34b5b8825453c5439897ebb69c7485da8`；同输入稳定、3 角色互异；改 core/persona/settings/prompt（临时文件）均使对应 bundle_hash 变化且 Prompt 改动触发 L1/L2 过期回源 | 通过 |
| P0-M2-18 | 非法 core/persona 同步 fail-closed | 独立配置探针：坏版本 `abc`/`1.0`/`01.0.0`/`1.0.0-test`/空白均 rc1、输出含 `PERSONA_MANIFEST_INVALID`；坏 JSON、缺文件、篡改、缺 core、rubric 权重 18→17 非法均 rc1；以上全部 `config_items`/`config_snapshots` 零变化（快照前后相等）；合法重复同步 rc0 changed=false 无新版本/审计行；无部分提交 | 通过 |
| P0-M2-19 | 分级缓存失效联动 | 独立配置探针：改 persona → 失效对应 `persona:<id>`/`bundle:persona:<id>`；改 core → 失效 `core:interview` + 全部 `bundle:persona:*`；改 settings → 失效 `settings:global` + 相关 bundle；改 scene1 内容 → persona bundle hash 不变、scene1 hash 变化；**观察**：当前实现每次 sync 都返回全量 12 个 invalidated keys（含 `bundle:scene1` 与全部 `bundle:persona:*`），即使 changed=false；无陈旧缓存风险但属保守过失效，登记 P1-03（不阻塞） | 通过 |
| P0-M2-20 | M1 旧库迁移幂等 | 候选-2 diff 无 schema/db 变更；候选-1 独立迁移探针（`git archive dc7c445` 旧库+M1 demo 数据，M2 代码 `init_business_schema_sync` 打开两次）已验 18 表不增不减、计数保留、WAL/busy_timeout=5000、旧题单 `qs:demo-app-001:v1` 10237 字符/旧报告 7060 字符不变，随后 `config_sync --with-personas` 与当前 CLI `interview` 在迁移库成功并保留旧数据；本轮 470 全量中的迁移相关测试通过 | 通过 |
| P0-M2-21 | Redis 三态 | 独立探针：无 `REDIS_URL` → `NullCache`（`l2=disabled`），离线 CLI/API 全流程通过；指向不可达 `redis://127.0.0.1:6399/0` → `NullCache` + 显式 warn 回退（不崩溃、不伪装命中）；本地可用 Redis `redis://127.0.0.1:6379/0` → `RedisCache`/enabled、PING=True、SET/GET/DELETE 往返成功；配置缓存 L2 命中/回填已实测（P0-M2-16）；`test_redis_cache.py` 9 passed | 通过 |
| P0-M2-22 | ≥6 轮 Mock 闭环/输入感知 | 独立 API：创建→8 轮回答→`awaiting_hr`→报告→HR 通过全流程；独立 CLI：默认 10 轮 `status=completed`；独立服务流：3 角色各 8 轮；不同答案/角色回复产生不同引用/追问/分数（输入感知，非静态 fixture）；全程无网络/真实 Key | 通过 |
| P0-M2-23 | 评分锚点/引用/维度聚合 | 仓库 `tests/test_m2_skills.py`（quote 原文定位、脱敏视图偏移切回、伪造 quote 拒绝、不可回验降级未充分考察）+ M2-08（伪造 quote 被接受变异）与 M2-09（未回验不降级变异）均 KILLED；独立 API/CLI/流探针报告 `question_scores`/`dimension_scores`/`evidence_refs`/`unexamined_items` 结构完整，未答维度为 `None` 且「未充分考察」；聚合由代码生成（final_report 为确定性代码，非 LLM 求和） | 通过 |
| P0-M2-24 | validator/fallback 非法计划 | 仓库 `tests/test_m2_skills.py` 覆盖未知 action/越权题号/第 3 次追问/总轮次超限/轮次用尽仍推进/未知 question_id，均给 reasons 并 fallback；独立变异 M2-10（取消单题追问上限）与 M2-11（fallback 选错题号）均 KILLED；M0 validator/fallback 断言在 322 中全部通过；本轮未另建独立 validator 注入脚本（见 §6 说明） | 通过 |
| P0-M2-25 | 记忆/矛盾/隔离 | 独立流探针 DB 实查：面试 `iv-mem-a` 第 2 轮提供 Mars 项目事实，第 6 轮面试官追问原文含「你在第2轮提到「……Mars 项目……」」；第 4 轮改口被 `challenge_contradiction` 指出并带轮次引用；另一场 `iv-mem-b` 仅答订单服务，memory/消息不含 Mars；全部业务表扫描除允许表外无 Mars 泄漏；窗口/摘要由配置有界；`test_memory_reference_contradiction_and_session_isolation` 通过 | 通过 |
| P0-M2-26 | 提前结束报告 | 独立 CLI `--answers-json` 1 轮 `early_end=true`：rc0 `completed`、turn_count=1、`unexamined_items` 非空且含「未充分考察」（样例 `['d01:未充分考察','d02:未充分考察','d04:未充分考察',...]`），未答维度 `dimension_scores` 为 `None` 不编造；独立服务层 early_end（2 轮后）同样进 `awaiting_hr` 并可 HR 淘汰 `completed`；API `/end` 用例在 m2_contract 62 中通过 | 通过 |
| P0-M2-27 | FinalReport 契约 | 独立 API 报告 200（`awaiting_hr` `hr_decision=null`；`completed` 含 `hr_decision=通过`/`hr_reason`/`hr_operator`）字段含 `persona_snapshot`（完整 64 位 prompt_hash/persona_version）、`question_scores`、`dimension_scores`、`communication`、`strengths`、`risks`、`next_round_suggestions`、`recommendation`、`evidence_refs`、`unexamined_items`、`prompt_meta`（compose/evaluate/persona，均含 64 位 hash）；独立 CLI 报告字段结构同；DB 中 `final_report_json`/`persona_snapshot_json` 与 API 值一致；**观察**：全正向样例 `risks=[]`，未独立触发非空风险条目（P2，见 §5） | 通过 |
| P0-M2-28 | HR 三态/理由/审计 | 独立 API：待定 → 仍 `awaiting_hr`、`pending_rounds` 累加、报告仍 200；淘汰空白理由 → 422 `HR_REASON_REQUIRED`、状态仍 `awaiting_hr`；通过 → `completed`，report `hr_decision=通过`/`hr_reason`/`hr_operator` 正确；终态后再回答/再决策均 409；`decision_feedback` 恰 1 行。独立 CLI：淘汰/待定缺理由与空白理由 4 组合均 exit2 `HR_REASON_REQUIRED`、DB `(awaiting_hr,None,0)`；带理由淘汰 exit0 `completed`、feedback `decision=淘汰`/`reason_text=项目经历与岗位要求不匹配`/`operator=hr`；通过无理由 exit0 `completed`、feedback `reason_text=""`；终态后决策抛冲突且 feedback 不增 | 通过 |
| P0-M2-29 | LLM 异常/fail-closed | 候选-2 独立流探针注入 `LLMProviderError("LLM_TIMEOUT")`：服务边界 code=`LLM_TIMEOUT`、`status=aborted`、无假报告（report=None）、不吞异常、step_runs 记 error 且 `output_json` 无 Traceback/密钥/PII；候选-1 独立注入 analyze(timeout)/plan(5xx)/compose(bad_schema)/evaluate(empty) 已验结构化错误/不推进/不伪造成绩，且候选-2 diff 未触及 `providers/`、`interview_graph.py`、`step_recorder.py`；`OpenAICompatibleProvider(api_key=None)` 抛 `ProviderConfigError` 不静默回退 Mock（候选-1）；仓库异常/real 模式测试在 470 通过；**观察**：API 层错误码/retryable 折叠与失败节点归属见 P1-04 | 通过 |
| P0-M2-30 | 12 节点/2 interrupt/异步/分库 | 独立运行 `build_interview_graph()`：图共 13 节点含 `__start__`/`__end__`，业务节点 12（11 主 + `fallback_plan`）；`should_end` 为条件边非节点；源码 `interrupt(` 恰 2 处；无同步 `.invoke(` 调用（异步 `ainvoke`/`astream`）；`AsyncSqliteSaver` 使用独立 `checkpoints.sqlite`，与业务库 `recruit.sqlite` 分库；scene1 16 节点经 m0 322 不回归；build 缓存不串会话状态 | 通过 |
| P0-M2-31 | 真实 kill 进程恢复 | 候选-2 独立子进程探针（`probe_c2_kill.py` + `kill_child_c2.py`）：场景一子进程答 2 轮后真 kill，新进程恢复 `in_progress/turn_count=2`、消息 4 条 `(turn_no,role)` 唯一，续答至第 8 轮 `awaiting_hr` 后消息 16 条无重复、报告存在、HR 通过 `completed`、feedback=1、重复 HR 决策抛异常且 feedback 仍 1；场景二子进程到 `awaiting_hr` 后 kill，恢复 `awaiting_hr`、报告 recommendation 稳定、通过 completed、feedback=1、step_runs 60 行；候选-1 独立 kill 探针已验 LLM 调用不翻倍（对照 24 次=kill 后 8+16 次；start 后 kill 0+24 次），候选-2 diff 未触及 start/resume 编排 | 通过 |
| P0-M2-32 | step_runs 完整/追溯/无 PII | 独立 API/流探针 DB：每次完整面试 `step_runs` 60/88 行，11 节点（aggregate_dimensions/analyze_answer/await_answer/compose_reply/evaluate_answer/final_report/hr_decide/init_interview/plan_turn/update_state/validate_turn_plan）、`step_run_id` 唯一、`trace_id` 透传（API 探针 `t-final` 入 DB）、`mode=mock`；`prompt_hash` 均 64 位；独立重算 4 个面试 Prompt 文件 sha256 与 step_runs 一致（analyze `f5381e05…`、evaluate `103434cd…`、compose `25876faa…`、plan `caeab32f…`），`init_interview` 记录 `persona:<id>@1.0.0` 对应 64 位 hash；`output_json` 无原始邮箱/手机/回答原文/密钥；正常 interrupt 行 `error="interrupted"` 重抛，异常节点记 error 不伪造成功 | 通过 |
| P0-M2-33 | API/SSE 契约与错误信封 | 独立 API 探针全 PASS：统一 envelope 6 键（ok/data/error/evidence_refs/meta/trace_id），`X-Trace-ID` 回传；不存在 report → 404 `INTERVIEW_NOT_FOUND`；`in_progress` 未答/答 1 题后均 409 `REPORT_NOT_READY`；`awaiting_hr` 报告 200（hr_decision=null）；删除 report 行的存在面试 → 409 `REPORT_NOT_READY`；`completed` 报告 200；未知角色 400 `UNKNOWN_PERSONA`；HR 待定 200/空白理由 422/通过 200；终态答题/决策 409；SSE 45 事件顺序 `snapshot→turn_start→reply_chunk*→turn_complete→awaiting_hr→done`，`Last-Event-ID=2.1` 重连无重复、后续 22 chunk 不丢、仍 done；候选-1 独立探针已验 SSE 期间 `/api/health` 并发 <3000ms（候选-2 未改 API/SSE 代码）；无内部 Traceback/密钥泄漏 | 通过 |
| P0-M2-34 | CLI 6+ 轮/JSON/human/错误路径 | 独立 CLI：默认 10 轮 `completed`、`--json` 字段与 DB 一致，报告含 action_history/question_scores/dimension_scores/unexamined_items/prompt_meta；human 模式 2 轮 exit0 输出轮次/追问/人设快照 hash/报告摘要/维度分/未充分考察；未知角色 exit2 `PERSONA_UNKNOWN`；未锁题单（draft）exit2 `QUESTION_SET_NOT_LOCKED`；`interview --help` exit0 且明确“通过允许省略；待定/淘汰必填，缺失或空白退出码 2 + HR_REASON_REQUIRED”；无网络/真实 Key | 通过 |
| P0-M2-35 | 覆盖率/变异/测试资产 | 7 目录聚合行 86.98%（7734/8892）/分支 72.67%（2141/2946）；分目录见 §1；新增生产代码全部纳入分母；冻结 16 变异：**14 KILLED / 2 SURVIVED（87.5%）**，存活 M2-07（显式 `llm_redacted_text` 路径）与 M2-13（analyze 模板 opening 标记删除）均为测试断言缺口，登记 P1-05，独立探针/静态核对候选生产行为无 PII 泄漏且 5 个 Prompt 开闭标记完整；测试资产 88/100；反模式 0；unit 16.87s≤120s；6 处 `# pragma: no cover` 均防御性 | 通过（附 P1-05；§7 口径） |
| P0-M2-36 | 文档口径/禁用残留/未验收清单 | `check_docs_consistency.py` PASS（6 文档）；源码/配置/测试无 `manifest.yaml`；`README.md:6` 徽标 `M0 signed · M1 accepted · M2 candidate (unverified)`、`:26` 更新 4 条 P0 修复与候选待复评、`:28` M1 已签收/6 场景一模板、`:29` 注明开发环境自测不构成独立验收证据、`:30` 声明 `interview_report.jinja2` 为预留模板、`:37` M2 候选待复评未验收、`:387` 报告 404/409/200 D-M2-06 契约、`:389` CLI 理由语义与实现一致；未验收清单明确；候选-1 P1-01 README 漂移已关闭；P2 文本小漂移见 §5 | 通过 |

## 3. 候选-2 修复复核要点

### F-P0-A（P0-M2-08、P0-M2-18）— 通过

- 修复点：`app/core/personas.py` 同时校验 `load_persona` 与 `load_persona_from_bundle` 的 version 为严格 semver（不允许前导零、预发布后缀、前后空白、非字符串）。
- 独立探针：`data/_eval/probe_c2_config_v2.py` 12 类非法版本全拒；合法 `1.0.0`/`2.10.3` 通过；config_sync 对 `abc`/`1.0`/`01.0.0`/`1.0.0-test`/空白均 rc1 + `PERSONA_MANIFEST_INVALID` + DB 零变化。
- 残留：无。

### F-P0-B（P0-M2-28）— 通过

- 修复点：`app/cli.py` `--hr-reason` default `None`；通过允许省略；待定/淘汰缺失或空白在写库前 exit2 `HR_REASON_REQUIRED`。
- 独立探针：`data/_eval/probe_c2_cli.py` 4 组无/空白理由均 exit2、DB `(awaiting_hr,None,0)`；带理由淘汰 exit0、feedback 正确；通过无理由 exit0、`reason_text=""`。
- 残留：无；仅 human 输出 cosmetic 项见 P2。

### F-P0-C（P0-M2-33）— 通过

- 修复点：`app/engine/interview_service.py::get_report` 先判存在 → 404 `INTERVIEW_NOT_FOUND`；再判 report → 409 `REPORT_NOT_READY`；`awaiting_hr`/`completed` 200；README:387 按 D-M2-06 写明三态。
- 独立探针：`data/_eval/probe_c2_api.py` 404/409/200/409（删 report 行）/SSE/HR/终态全过；`data/_eval/probe_c2_indep.py` 独立复验 404/409/200。
- 残留：无。

## 4. 独立探针与硬门槛证据索引（已消费，临时物评审后清理）

- 配置/人设/缓存：`data/_eval/probe_c2_config_v2.py`（日志 `probe_c2_config_v2.log`，`PROBE_CONFIG_FAILED=0`）；独立 bundle_hash 重算见 §2 P0-M2-17 命令输出。
- API/SSE：`data/_eval/probe_c2_api.py`（`probe_c2_api.log`，全 PASS）；独立建模探针 `data/_eval/probe_c2_indep.py`（`probe_c2_indep.log`，`PROBE_INDEP_FAILED=0`，仅 import app 公开模块，不复用 tests/）。
- CLI：`data/_eval/probe_c2_cli.py`（`probe_c2_cli.log`，`PROBE_CLI_FAILED=0`）；human 模式与错误路径补充实测（`cli_human.log`、`cli_bad_persona.log`、`cli_unlocked.log`）。
- 服务流/记忆/提前结束/LLM 异常：`data/_eval/probe_c2_flow.py`（`probe_c2_flow.log`，`PROBE_FLOW_FAILED=0`）。
- kill-resume：`data/_eval/probe_c2_kill.py` + `kill_child_c2.py`（`probe_c2_kill.log`，`PROBE_KILL_FAILED=0`）。
- 变异：`data/_eval/mut_m2.py`、`m2_frozen` 副本；结果 `data/_eval/mutation_m2_c2_results.json`（total16/killed14/survived2/errors0/35.7s）。
- 覆盖率：`data/_eval/coverage_m2.json`（7 目录统计见 §1）。
- 电池：`full_1.log` / `full_2.log` / `m0_contract.log` / `m1_contract.log` / `m2_contract.log` / `unit.log` / `integration.log` / `e2e.log` / `redis_cache.log`（与 §1 数字一致）。

## 5. P1 / P2 登记

### P1（非阻塞，建议随 M3 或下一候选收敛）

| ID | 位置 | 事实/证据 | 建议 |
| --- | --- | --- | --- |
| P1-01 | README.md | **已关闭**：候选-2 已对齐徽标/M1 已签收/M2 候选/11 模板/`interview_report` 预留/404-409-200/CLI 理由语义；`check_docs_consistency.py` PASS | 无需动作；保留回归 |
| P1-02 | `app/services` 覆盖率 | 单目录行 77.07% / 分支 65.93% 低于 80/70（聚合达标）；`app/services/knowledge.py` 64.17%/44.57%；`app/core/personas.py` 82.49%/66.25%；`app/skills/scenario2.py` 82.28%/65.73%（行升破 80、分支仍 <70） | 补 knowledge 降级分支与 persona/scenario2 失败分支单测，或由 Lead 书面接受目录风险 |
| P1-03 | `app/core/config_store.py` config-sync 失效列表 | 独立探针在 `changed=false` 的重复同步中，`invalidated_keys` 仍为全量 12 项（含 `bundle:scene1` 与全部 `bundle:persona:*`）；改 scene1 内容不会改变 persona bundle_hash，但一次 sync 会让 scene1 与全部 persona L1/L2 失效 | 按实际变更项计算受影响 key/bundle 子集；若保留收敛全量语义，至少在文档/注释明确“保守全量失效，无陈旧风险” |
| P1-04 | `app/engine/interview_service.py` LLM 错误映射/step_runs 失败节点 | 候选-1 独立探针：API 层把上游超时/5xx/坏 JSON/空回复折叠为 `INTERVIEW_RUNTIME_ERROR`/`retryable=false`，且 4 类失败节点 `error_nodes` 均记 `analyze_answer`；候选-2 独立流探针在服务边界可见 `LLM_TIMEOUT`（code 保留），但候选-2 diff 未改 API 错误映射/失败节点归属 | 在 API 保留上游 code/retryable（如 `LLM_TIMEOUT`/`LLM_UPSTREAM_ERROR`/`LLM_SCHEMA_ERROR`），失败步骤记录实际节点；不影响 fail-closed 不变量 |
| P1-05 | 测试断言缺口（变异 M2-07、M2-13） | 冻结 16 变异中 14 KILLED，2 SURVIVED：① M2-07 `app/skills/scenario2.py::_redacted_answer` 显式分支外变异为返回原文，`tests/test_m2_skills.py` 目标用例未显式传 `llm_redacted_text`，且相关 M2 测试 43 passed 未杀死；② M2-13 删除 `prompts/interview_answer_analyze.jinja2` opening `<<<UNTRUSTED_DOCUMENT>>>`，`tests/test_prompts_m1.py` 仅断言 `"UNTRUSTED_DOCUMENT" in rendered.user`（closing 标签也含该子串），相关 38 passed 未杀死 | 补 2 条断言：① 调用 analyze Skill 时显式传 `llm_redacted_text`，断言发给 LLM 的 user 仅含脱敏文本且 quote 回切原文；② 对 5 个面试模板分别断言 `user` 以 `<<<UNTRUSTED_DOCUMENT>>>` 开头段并含 `<<<END_UNTRUSTED_DOCUMENT>>>`（或逐字断言 opening 行）。补测前不隐藏 14/16 事实 |

### P2（观察/记录）

- `# pragma: no cover` 共 6 处：`app/api/app.py:564,575`、`app/core/config_store.py:290`、`app/core/db.py:1013,1083,1330`，均为防御性兜底，未掩盖核心业务逻辑。
- 全正向答案样例的终评报告 `risks=[]`（`final_report` 仅对维度分 <4.0 生成严重度风险条目）；风险聚合代码与字段结构存在，但未独立构造高风险回答触发非空条目；P0-M2-27 的字段结构已验，列 P2 覆盖观察。
- `prompts/interview_report.jinja2` 仍为预留模板（不参与确定性终评报告生成）；候选-2 README:30/387 已明确声明并纳入 persona bundle 版本+sha256 校验，原误导性口径已关闭，保留 P2 记录。
- CLI human 输出 cosmetic：`action=end_interview` 后仍打印「下一题：…」；HR 终局决策行显示「理由：」为空而报告字段 `hr_reason=None`（JSON 行为正确）；不影响退出码/落库/契约，列 P2。
- `tests/test_m2_config_bundle.py:83` 注释称“全部 7 个子项”，实际 persona bundle 为 8 项（core+persona+settings+5 prompts）；仅注释计数漂移，列 P2。
- 正常 interrupt 的 step_runs 记录 `error="interrupted"`（非真实失败）；属审计正常语义，报告/错误信封不将其当失败；列 P2 说明。
- 全量测试唯一 warning 为第三方 `fitz` FutureWarning，非本项目代码。
- 探针自身首轮修正：API 创建面试未显式传 `interview_id` 时自动生成 id（后续改用返回 id）；`FrozenBundle` 无 `meta` 属性改从 `snapshot.items_hash` 重算；均属探针假设修正，不作为产品缺陷。

## 6. 未验收清单（不阻塞 M2 签收，但不得宣称已验收）

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 真实 LLM 输出质量（DeepSeek/OpenAI 兼容） | 未验收 | `.env` 受安全策略保护，本轮未读取/绕过；Lead 自报不作为独立证据；Mock 证据不冒充真实质量；无 Key 的 `ProviderConfigError` 已独立验 |
| 真实外部服务业务链路（Milvus / MinIO 应用级全链路） | 未验收 | M1 仅记录开发环境自测；本轮仅在组件级实测本地 Redis 6379（PING/SET/GET 与 L2 命中回填），未将真实 Redis 接入完整面试 API 全链路；Milvus/MinIO 应用级链路未独立复测 |
| 前端 Web 工作台 / 面试间页面 / SSE 浏览器展示 | 未验收 | M3 范围 |
| 飞书 Bot 接入与回执 | 未验收 | M4/后续 |
| `make eval` / `scripts/run_eval.py` / `docs/EVAL_REPORT.md` | 未验收 | Mod-09 属 M4；当前不存在，不把计划当证据 |
| 真实生产部署 / 多实例一致性 / 真实用户流量压测 | 未验收 | 超出 M2 |
| P0-M2-24 独立 validator 直接注入探针 | 未验收（已由仓库测试+变异覆盖） | 仓库 `test_m2_skills.py` 全过 + M2-10/11 变异 KILLED；未另写独立注入脚本（候选-1 同口径） |
| P0-M2-27 非空 `risks` 独立路径 | 未验收（字段结构已验） | 全正向答案 `risks=[]`；未独立构造高风险回答触发非空 severity/turn 条目 |
| P0-M2-14 候选-2 独立锁角变更探针 | 未验收（承继候选-1 独立证据） | 候选-2 diff 未触及锁角/恢复逻辑，仓库 m2 62/全量 470 回归通过；候选-1 独立流探针已验临时改 `friendly_hr` 后旧会话锁角保持、新会话用新版本；未在候选-2 重复搭建同一探针 |
| 真实 Redis 下的完整 API 面试全流程 | 未验收（组件级已验） | 同真实外部服务项 |

## 7. 签收建议与判定口径

- **签收建议**：**建议签收 M2 candidate-2（`m2-candidate-2` → `bda90c0`），允许进入 M3**。36 条 P0 在既定口径下全部通过：4 条候选-1 P0 已由独立探针确证关闭，其余 32 条经候选-2 diff、独立探针与 470/322/86/62 回归确认不回归；无行为级 P0 阻塞。
- **P0-M2-35 判定口径（必须明示）**：本轮按「候选实际生产行为正确性 + §4.4 存活变异按 P0/P1 定性」口径，将 M2-07/M2-13 两个存活变异定为 **P1-05 测试缺口**（候选生产路径经独立探针/静态核对无 PII 泄漏、模板边界完整），P0 行为变异 14/14 杀死、全部已执行变异杀死率 87.5% ≥70%，故 P0-M2-35 记「通过（附 P1-05）」。**若 lead-2 的口径要求把这两处测试缺口也视为 P0 变异分母并强制 100% 杀死，则 P0-M2-35 应改判「未通过」，需候选-3 补上 §5 P1-05 的两条断言后复评**。本报告不隐藏 14/16 的事实与最小复现。
- **测试资产**：88/100（≥80，无红线否决）；P1-05 两条断言建议在 M3 首个 PR 前补齐，避免 PII 脱敏分支与 Prompt 开闭边界回归失守。
- **复评边界**：本轮仅写 `docs/reviews/m2-review-002.md`，未改业务代码/测试/配置/文档；未读取/绕过 `.env`；未 push/未改 tag。评审临时物 `data/_eval/`、`.coverage`、`pytest-of-*` 及根目录测试临时文件在收尾时清理（保留 `data/_g1`、`data/_ops`），工作树最终仅 `?? docs/reviews/m2-review-002.md`。
