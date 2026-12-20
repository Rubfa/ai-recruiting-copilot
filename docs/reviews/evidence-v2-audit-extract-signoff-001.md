# evidence-audit 摘出同步链路签收记录（signoff-001）

- 日期：2026-12-21
- 签收人：lead-2（执行 Lead）；独立复评：evaluator-2（`docs/reviews/evidence-v2-audit-extract-review-001.md`）
- 候选 commit：`dff660ca41892ff574ef04e2f2fbf50664ede609`（父 `49ec6ea`；8 files +222/-137），候选 tag `evidence-v2-audit-extract-candidate-1`
- 复评报告归档 commit：`ffc92be`
- 结论：**通过并签收**（复评：P0=0 / P1=0 / P2=3 非阻塞）；签收 tag `evidence-v2-audit-extract-accepted` 指向本记录所在提交；S4 当前代码基线为 `dff660c`。不 push；不触碰 8000；不读/改 `.env`；旧 tag（含 `evidence-v2-audit-extract-candidate-1`、`audit-p0-accepted`、S1/S2/S3 签收与候选 tag、M3/RAG 基线 tag）全部不动；M3 用户验收代码基线仍为 `8e1d3be`；M4/M5 未启动。

## 1. 交付范围

本轮为同步链路收口，不改评分、证据与审计资产：

- 默认 `match_draft` 移除 `evidence-audit` 调用及仅同步路径使用的合并/中间变量/映射；默认 `state.evidence_audit` 为 `None`，默认 `step_runs` 不再写同步审计摘要。
- `evidence-audit` 的 manifest、Prompt、handler、阈值/verdict 常量、Mock、9 个 Skill 注册全部保留；可离线/显式直调，仍不改变任何维度分/总分；`validate_dimension_evidence` 仍是默认链路唯一证据裁判。
- 总分/维度分/`evidence_refs`/`evidence_spans` 落库/去重/降级/repair/蓝军复评/16 节点 23 边冻结契约不变；未改 config、taxonomy、persona、其它 Prompt、settings、前端、`.env`、数据库 schema。
- 测试显式迁移（无删除弱化、无 skip/xfail）：原同步审计断言改为“默认不调用”，评分卡/阈值/异常/不改分覆盖迁至 `_direct_audit` 显式直调用例；新增默认链路不调用测试，函数数 673→674。
- README 更新为当前 674 passed 与审计口径；项目规则新增根 `AGENTS.md`（单独 commit，见 §6）。

## 2. 门禁证据矩阵（Lead-2 独立执行，`dff660c` 干净树）

| 检查 | 实测结果 | 结论 |
| --- | --- | --- |
| `python -m compileall app scripts` | rc=0 | 通过 |
| 全量 `pytest -o addopts="" -q` | **674 passed, 1 warning**（211.46s；fitz FutureWarning 既有） | 通过 |
| 契约计数 | m0 322（59.19s）/ m1 88（19.76s）/ m2 63（57.02s）/ m3 11（7.42s） | 通过 |
| scene1 契约 | 8 passed（1.77s） | 通过 |
| S3 定向（`test_repair_candidate_whitelist.py` + `test_match_score_v2.py` + `test_evidence_v2_s2.py`） | 74 passed（18.91s） | 通过 |
| 受影响 10 文件定向 | 223 passed（44.51s） | 通过 |
| README 守卫 `tests/test_m0_contract.py::test_readme_status_is_honest` | 1 passed（收集数 674） | 通过 |
| `validate_golden.py --strict` | PASS（3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0） | 通过 |
| `check_docs_consistency.py` | PASS（6 份文档） | 通过 |
| `git diff --check 49ec6ea dff660c` | rc=0 | 通过 |
| 干净归档定向 | 默认 `git archive HEAD` 与 `git -c core.autocrlf=false archive HEAD` 四文件各 **153 passed** | 通过 |
| `git status --short` | 干净；无截图/临时物入库 | 通过 |

独立探针 `data/_lead_audit_extract_gate/probe_audit_extract.py`（不依赖项目测试夹具，gitignored；输出 `probe_audit.out`）：**25/25 PASS**。

- 默认链路（PII 简历）：`total=59.6/scored`；调用 `{extract_profile:1, resume_extract:1, match_scores:1, blue_team_review:1}`、`evidence_audit=0`；`state.evidence_audit=None`；`step_runs` 8 行，`match_draft` 单行 `match-score@v0.2`、`skills=['resume-extract','match-score']`，无 audit 摘要/原文/PII；报告无 audit 字段；`evidence_refs=10`。
- 显式直调 `evidence-audit`：返回恰 10 键评分卡（`supported=true`/`verdict=pass`/`confidence=0.82`/`rubric_version=evidence-dimensions-v1`，`meta.prompt_version=evidence-audit@v0.1`），LLM 输入恰 5 键，调用 1 次，`resume-009` 总分 68.7 不变，无 PII；超时显式 `LLM_TIMEOUT`。
- registry 9 Skill 含 `evidence-audit`；资产相对 `49ec6ea` 零 diff；50 kit 抽取 50/50 成功、catalog 2593；`resume-009` 默认 `total=68.7/scored`、`audit=0`、`evidence_refs=11`；图 16 节点且 23 条关键冻结边齐全。
- 首跑 2 项 FAIL 为探针自身假设错误（audit data 无 `status/prompt_version`，版本在 `meta`；`evidence-audit` 资产本无 `SKILL.md`；图构建需 `EngineDeps`），修正后全过，非产品缺陷。

## 3. 独立复评结论与证据

evaluator-2 只读窄复评（`docs/reviews/evidence-v2-audit-extract-review-001.md`，104 行；独立门禁 + 自建探针）：

- 结论 **通过（P0=0 / P1=0 / P2=3 非阻塞）**；范围恰 8 文件，config/prompts/personas/settings/前端/`.env` 零 diff；未改旧文档与 tag。
- 独立门禁：compileall rc0；全量 **674 passed, 1 warning 193.55s**；定向 81 passed（含 README 守卫）；m0 322 / m1 88 / m2 63 / m3 11；scene1 8；golden strict / check_docs PASS；`git diff --check` rc0；默认干净归档 4 文件 **153 passed（10.06s）**；5 个 Prompt 归一化 hash 双快照一致。
- 自建探针 **51/51**：默认调用计数无 audit、state None、step_runs 8 行、match_draft 仅 `resume-extract`+`match-score`、total 59.6/scored、refs 10、state ids 12、维度 quote/span/evidence_ids 回填不变；repair/蓝军/降级/落库白名单不变；直调 audit 10 键/5 键输入/不改分、low→manual、unsupported→reject、bad schema/timeout 显式 error；registry 9 Skill、16 节点、50 kit 全过；函数数 673→674 仅 +1 且无 skip/xfail；显式 step_runs 14 键白名单测试保留。

## 4. P2 非阻塞边界与口径

- **P2-1（默认可见性收敛）**：默认 `state`/`step_runs` 无审计摘要符合摘出目标；`MatchReport/report_json/API` 原本无 audit 字段，本轮未新增；若运营侧需要查看独立审计结果，需显式直调入口或后续另行拍板。
- **P2-2（显式直调失败语义）**：显式直调失败从旧 `state.unverified` 映射变为 `SkillResult.error`（`LLM_TIMEOUT`/`LLM_BAD_SCHEMA`/`LLM_BAD_JSON`），fail-closed、不改分；离线调用方须检查 `SkillResult.ok`，旧测试已迁移。
- **P2-3（无公开入口）**：离线/显式直调通过 Python registry/handler 实现，未新增 CLI 子命令或 HTTP 路由。
- **既有边界**：默认 `git archive` 全量仍受 `core.autocrlf=true` 影响（历史 47 项 `PERSONA_TAMPERED` 基线未扩大；本轮独立只跑归档定向 153 passed）；显式 `step_recorder.error_message` 截断不脱敏属既有边界；`evidence-audit` 阈值 `0.6/0.75/0.9` 仅启发式分流、未标定。

## 5. 未验收边界

- 未在真实 LLM/真实网络下验收 `evidence-audit` 显式直调或默认链路时延/token；未做 audit 阈值标定。
- 未执行 S4 真实简历抽查/统计指标/6–8 份人工标注；未做 S5 真实 A/B；未独立重跑默认 `git archive` 全量；未验收真实 Redis/MinIO/Milvus/BGE/浏览器 E2E/多进程/旧 8000 重启；未 push。

## 6. S4 口径与后续

- 按用户 m06813 调整：**S4 不再做 6–8 份人工标注标准 JSON**；改为用户本人一份真实简历端到端抽查，36 份 golden 与 schema 本轮不改；真实 PII 仅留本地，报告必须脱敏，不读/打印 `.env` 与 Key；抽查使用隔离 `--data-dir`、单次 `--decision 待定` 控成本，抽查者独立于实现方；结论只能写“用户真实简历单份抽查，统计指标/6–8 份人工标注未验收”，不得包装为完整 golden/S4 验收。
- 待用户提供简历与 JD 路径后，由独立抽查者按 runbook 执行；执行前先完成测试卫生小候选与签收（`tests/test_m0_contract.py`、`web/e2e/zz-quality.spec.ts`，不动 `app/**`）。
- 测试卫生候选通过后，再按 lead 派单放行 coder-2 下一候选（职责统一/证据校验单入口等）；S5 之前冻结；不 push、不碰 8000、不启动 M4/M5。
