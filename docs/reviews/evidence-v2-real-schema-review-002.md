# 证据 v2 真实模式候选-2 独立复评（review-002）

- 复评对象：`evidence-v2-real-schema-candidate-2` → `3a86c2adc70f6e9fb7a5782196f50b41c3f10a0c`（父 `4e975a92162eadb4f27f1abe46abe30e4f5dcd27`，`fix(evidence-v2): 候选-2 学历语义绑定(P1-1)与错误披露/审计治理(P2/P3)`）
- 复评者：evaluator-3（零项目历史，只依据当前仓库与本次独立实测；不继承任何旧评审结论，作者自报数字均重新核验）
- 复评日期：2026-12-21
- 复评范围：`4e975a9..3a86c2a` 范围/诚信审计；P1-1/P2-1/P2-2/P2-3/P3 逐项复核；独立门禁、干净 archive、独立探针；真实 `.env` 端到端复测状态。不修改代码/测试/配置/README/`.env`，不 commit/push/tag，不触碰 8000 服务。
- **建议结论：变更请求（暂缓最终签收）** — 自动化复核范围内 **P0=0 / P1=0**，门禁与探针未发现新的阻塞代码缺陷；但 **P1-1 的“真实 `.env` + 用户真实简历端到端复测”未执行、未验收**（未提供真实简历/JD 路径，且本次无真实 LLM 费用授权），因此**不得签收 P1-1 端到端部分**，候选-2 暂不能整体签收。待 Lead 提供路径与授权、本人补做隔离真实复测并确认进入 `match_draft`/`match-score`、产出 11 维与证据回验后，方可改判最终签收。遗留 P2（州名 `MA` 边界、`README.md:30` 陈旧计数括注）与 P3/召回缺口建议在下一候选修复（非阻塞）。

## 1. 基线核验

| 项 | 独立观察 | 结论 |
|---|---|---|
| 当前分支/HEAD | `main`；`git rev-parse HEAD` = `3a86c2adc70f6e9fb7a5782196f50b41c3f10a0c` | 通过 |
| 远端一致 | `git ls-remote origin refs/heads/main` = 上述同一 SHA | 通过 |
| 父提交/提交信息 | `git show -s --format='%P%n%s' 3a86c2a` = `4e975a92162eadb4f27f1abe46abe30e4f5dcd27`；标题与基线一致 | 通过 |
| 附注 tag | `git cat-file -t evidence-v2-real-schema-candidate-2` = `tag`；tag 对象 `1fcfdaaa2bef718404fd7f450f1d6c927679f514`，peel 后 = `3a86c2a`（本地；未推送/未改动） | 通过 |
| 工作树 | 复评前 `git status --porcelain` 仅 `?? candidate-2-plan-and-acceptance.md`（本地计划稿，未入库）；本报告写入前无其他未跟踪/修改文件 | 通过 |

## 2. 范围、diff 与诚信审计

`git show --stat 3a86c2a` 实测：**13 files changed, 280 insertions(+), 29 deletions(-)**，与作者范围声明一致。

```text
README.md                                          |  12 +-
app/core/error_summary.py                          |  29 ++++-
app/domain/models.py                               |   3 +
app/domain/resume_evidence.py                      |   3 +-
app/engine/graph.py                                |   8 +-
app/skills/base.py                                 |  10 +-
app/skills/manifests/extract-profile/manifest.json |   4 +-
app/skills/scenario1.py                            |  77 +++++++++++-
prompts/extract-profile.jinja2                     |   5 +-
tests/test_evidence_v2_p0.py                       | 135 ++++++++++++++++++++-
tests/test_m1_prompt_wiring.py                     |  10 +-
tests/test_m1_step_audit.py                        |   6 +-
tests/test_prompts_m1.py                           |   7 +-
```

| 审计项 | 观察 | 结论 |
|---|---|---|
| 冻结模板 | `git diff 4e975a9..3a86c2a -- app/skills/assets/resume-template-v1.json` 无输出；文件 7557B，sha256 `559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80`，未改 | 通过 |
| 禁改路径 | diff 未触及 `config/**`、`web/e2e/**`、`tests/fixtures/**`、golden、schema/16 节点/23 边/评分公式；无 `scripts/**` 改动 | 通过 |
| 测试诚实性 | 仅 4 个测试文件改动（`+150/-8`）；无新增 `skip`/`xfail`；已删除/改写的旧断言仅为 prompt 版本计数（`extract-profile@v0.1→v0.2`、7→8 模板白名单）、manifest 1.0.1 等版本适配，未弱化语义断言 | 通过 |
| 新增测试 | `tests/test_evidence_v2_p0.py` 新增 `test_handler_second_schema_failure_carries_failure_retry_audit`、`test_degree_quote_matches_english_abbreviations_and_rejects_false_positives`（35 组 cases）、`test_extract_profile_accepts_english_msc_degree_quote`，并扩展错误前缀探针 | 通过 |
| prompt/manifest 升版 | `prompts/extract-profile.jinja2` front-matter `version: "v0.2"`，3288B，sha256 `93f6e8a7933460046c6d85c52eb870b517c0554d4c35e7e3dad560d299074546`；manifest `version: "1.0.1"`、`prompt_version: "extract-profile@v0.2"`，4073B，sha256 `52c307d6750c7318191929c0b0dfe8a6154aa6bcd2ad3eb934800e6b0152bc13` | 通过 |
| 密钥/PII 入库 | 跟踪文件与本次 diff 未发现 `.env`、真实密钥或真实简历 PII；历史文件清单仅有 `.env.example`，未见 `.env` 入库；扫描到的 7 处 API Key 样式命中均为既有测试/评审文档中的合成示例串，不属于本次 diff 新增。`.env` 本体未被读取/打印，`git show`/diff 仅针对跟踪文件 | 通过 |
| 作者自报独立复核 | 作者声明“collect 702、定向 60 passed、探针 20/20、golden/check_docs PASS”：collect=702、4 文件定向 60 passed、golden/check_docs PASS 独立复核一致；作者探针 20/20 **未作为证据**，未运行其脚本，改用本报告独立探针 | 部分采纳（探针以本报告为准） |

## 3. 逐项判定（P0 / P1 / P2 / P3）

| 验收项 | 关键证据 | 实际观察 | 结论 |
|---|---|---|---|
| P0（范围/冻结/无回归） | diff 审计、全量门禁 | 冻结资产/配置/节点边数/评分公式未改；13 文件范围吻合；702 全量测试通过 | 通过（P0=0） |
| P1-1 学历语义绑定（自动化） | `app/skills/scenario1.py:297-360`；prompt v0.2；`tests/test_evidence_v2_p0.py` | 英文/缩写学历模式与等级映射生效；`MSc` 中英混合引文与 `Master of Science` 等 38 项接收全部通过；`MS Office`/`Master data`/`postdoctoral`/`Ms.`/等级不一致等 24 项拒绝全部通过；profile 探针 8/12 通过（含 `MSc` 引文不再判 unknown）；州名边界 4 项失败另列 P2 | **通过（自动化范围）**，见 P2 边界 |
| P1-1 学历语义绑定（真实 `.env` 端到端） | 本次未执行 | 缺真实简历/JD 路径与真实 LLM 费用授权；未发起真实调用；**真实 `.env` 真实简历复测未验收**；不签收 P1-1 端到端 | **未验收** |
| P2-1 错误前缀白名单 | `app/core/error_summary.py:23-40, 106-121`；独立探针 23/23 | 白名单固定 8 个已知前缀，与 `graph.py` 8 个 `_skill_error_text` 生产者一致；`foo:`、`arbitrary_prefix:`、`resume_extract_failed_extra:`、`master:`、`FOO:`、`secret@example.invalid:` 等未知/伪造前缀全部收敛为 `RUN_FAILED` 通用提示；已知前缀+未知码收敛 `prefix:RUN_FAILED`；空串保持 `None` | 通过 |
| P2-2 README 计数 | `README.md:30,35,101,299,344`，`check_docs_consistency.py` | 5 处“当前全量”计数均已统一为 702；无残留“当前全量 699/674 passed”；collect 实测 702，文档一致性脚本 `PASS`。**但 `README.md:30` 的 audit-p0 历史叙述中仍写“`pytest --collect-only` 计数（当前 699）”，该括注已陈旧（现为 702）**；check_docs 未覆盖该历史括注 | **基本通过（主问题已修复；残留 P2 文档陈旧，非阻塞）** |
| P2-3 失败态重试审计 | `app/skills/scenario1.py:653, 682, 731`；`app/skills/base.py:39, 296`；`app/domain/models.py:438`；`app/engine/graph.py:827-839`；`app/engine/step_recorder.py:342-365` | 二次 schema 失败后 `SkillError.audit.resume_evidence_meta` 仅含 `failed/retry_count/retry_error_code/retry_error_summary`；graph 失败分支透传到 state `resume_evidence_meta`；探针 S1-S5 全过：请求数 ≤2（最多 1 次重试），tokens=300，`retry_count=1`，摘要已脱敏（仅字段路径+原因，无 marker/PII）；业务错误/无效 JSON 不重试且 `retry_count=0`；错误信封 `model_dump` 与 step 摘要无 marker/PII；API `_screening_view` 错误脱敏且不含模板名 | 通过（摘要载荷函数实测；真实数据库行未单独起库核对，见“未验收”） |
| P3 注释陈旧 | `app/domain/resume_evidence.py:59-60` | 原“与模板 `field_types` 对齐”的陈旧矛盾已改写；残留轻微措辞问题：注释仍引用代码/资产中不存在的 `field_types/array_field_rules` 名称，实际对应 `SLOT_LIST_FIELDS`/`NON_EMPTY_LIST_FIELDS` 等代码清单 | 通过（残留 P3 措辞，非阻塞） |
| P2（复评前观察）州名 `MA` 边界 | `app/skills/scenario1.py:319, 342, 358`；独立探针 | **未修复**：`_US_STATE_MA_RE = re.compile(r",\s*MA\b")` 仅匹配“逗号+大写 `MA`”，且区分大小写；`IGNORECASE` 的裸 `ma` 模式仍命中 `Boston MA`、`Boston, ma`、`boston ma`、`Boston,ma`。19 项边界探针 12 项失败；profile 12 项中 4 项失败（本科引文被降 `unknown`，硕士声明配本科引文反被接受为 `master`——fail-open） | **未通过（遗留 P2，非阻塞但建议修复）**，见下 |

### P2 州名边界最小复现与影响

- 位置：`app/skills/scenario1.py:319` 裸 `MA` 正则（`re.IGNORECASE`）；`:342` `_US_STATE_MA_RE = re.compile(r",\s*MA\b")` 区分大小写且只覆盖英文逗号；`:358` 仅对 `en_quote` 做该替换。
- 最小复现（直接调用模块函数，实测）：

```python
from app.domain.enums import DegreeLevel
from app.skills.scenario1 import _degree_quote_matches

assert _degree_quote_matches(DegreeLevel.BACHELOR, "BS in Computer Science, Boston MA") is True   # 实际 False
assert _degree_quote_matches(DegreeLevel.MASTER, "BS in Computer Science, Boston MA") is False    # 实际 True
assert _degree_quote_matches(DegreeLevel.BACHELOR, "BS in Computer Science, Boston, ma") is True   # 实际 False
assert _degree_quote_matches(DegreeLevel.MASTER, "BS in Computer Science, Boston, ma") is False    # 实际 True
```

- profile 级实测（`_build_verified_profile`）：
  - 声称本科 + 引文 `BS Computer Science, Boston, ma` / `BS Computer Science, Boston MA` → 实际 `degree_level=unknown`、`unverified_fields=["degree_level"]`、`education_count=0`；在真实链路中会与 P1-1 原症状类似走到人工复核，而不是正确识别本科。
  - 声称硕士 + 引文 `BS Computer Science, Boston, ma` / `BS Computer Science, Boston MA` → 实际 `degree_level=master`、`unverified_fields=[]`、`education_count=1`；**等级不一致未 fail-closed，属于 fail-open**。
- 建议（非阻塞修复方向）：将州名剔除规则扩展为大小写不敏感的逗号形式（`, ma`）与无逗号城市+州形式（`Boston MA`），并用前瞻/上下文约束避免误删学位语境（如 `MA in Economics`、`M.A.`）；同步补充 `Boston MA`/`Boston, ma`/`boston ma`/`Boston,ma` 的本科接收、硕士拒绝、profile 一致性测试。
- 另：额外召回观察 8 项中 7 项未命中（非任务硬门槛，记录为非阻塞召回缺口）：`Master of Teaching`/`Master of Computing`/`Master of Information Systems`/`Master of Cybersecurity`/`Master of Artificial Intelligence`（`app/skills/scenario1.py:307` 列举表尚未覆盖），以及 `MS. Computer Science`/`BS. Computer Science`（`MS` 需 `in|degree` 语境、`BS` 后带句点被 `:322,332` 排除）。这些是英语专业名称/带点缩写召回覆盖问题，不影响本次已列硬边界判定。

## 4. 独立门禁：原始命令与观察结果

全部命令由 evaluator-3 独立运行，使用项目 `.venv/Scripts/python.exe`；未读取作者日志、未依赖旧评审结论。工作树保持干净（仅本地计划稿未跟踪）；日志在临时目录 `data/_eval_realschema2_tmp/logs/`（结束前清理）。

| 门禁 | 原始命令（摘要） | 观察结果（原始摘要） | 结论 |
|---|---|---|---|
| 全量 pytest | `.venv/Scripts/python.exe -m pytest -q` | `702 passed, 1 warning in 187.79s (0:03:07)`；墙钟约 190s；唯一 warning 为 `fitz` FutureWarning（既有依赖，与本次 diff 无关）；无 failed/skipped | **通过** |
| m0_contract | `... -m pytest -q -m m0_contract` | `322 passed, 380 deselected in 51.90s` | 通过 |
| m1_contract | `... -m pytest -q -m m1_contract` | `88 passed, 614 deselected, 1 warning in 17.43s` | 通过 |
| m2_contract | `... -m pytest -q -m m2_contract` | `63 passed, 639 deselected in 51.36s` | 通过 |
| m3_contract | `... -m pytest -q -m m3_contract` | `11 passed, 691 deselected in 7.26s` | 通过 |
| collect-only | `... -m pytest --collect-only -q` | 按文件计数求和 = **702**，与全量运行一致 | 通过 |
| compileall | `... -m compileall -q app scripts` | 退出码 0，无输出 | 通过 |
| git diff --check | `git diff --check 4e975a9..3a86c2a`；`git diff --check` | 均退出码 0，无空白错误 | 通过 |
| golden strict | `... scripts/validate_golden.py --strict` | `PASS`（3 JD × 36 份合成简历；`pii_hits=0`；退出码 0） | 通过 |
| 文档一致性 | `... scripts/check_docs_consistency.py` | `PASS`（退出码 0）；README 计数 702 与 collect 一致 | 通过 |
| 定向 4 文件（工作树） | `test_evidence_v2_p0.py`、`test_prompts_m1.py`、`test_m1_prompt_wiring.py`、`test_m1_step_audit.py` | `60 passed`（墙钟约 7s） | 通过 |

## 5. 干净 `git archive 3a86c2a` 验证

- 命令：`git archive --format=tar 3a86c2a | tar -x -C data/_eval_realschema2_tmp/archive-3a86c2a`；解包后按 `git ls-tree -r --name-only 3a86c2a` 逐文件核对：共 **391** 个跟踪文件，**0 缺失**。
- 环境：本机全局 `core.autocrlf=true`（`git config --show-origin core.autocrlf` 实测）；解包后 298 个 `.py/.md/.json/.jinja2` 文本文件中有 **215** 个带 CRLF（本机检出的行尾转换事实，非仓库内容差异）。
- 在解包目录内用项目 `.venv/Scripts/python.exe` 运行关键定向测试（`tests/test_evidence_v2_p0.py`、`tests/test_prompts_m1.py`、`tests/test_m1_prompt_wiring.py`、`tests/test_m1_step_audit.py`）：**`60 passed in 5.66s`**，退出码 0。
- 边界说明：干净 archive **只跑了上述 4 个关键定向文件（60 项）**，未在 archive 内重跑全量 702；全量 702 的证据来自工作树运行。两者合计覆盖全量门禁与干净归档关键链路，但“从干净 archive 全量运行”本身仍属**未验收**。

## 6. 独立探针（129 项）

- 探针：`data/_eval_realschema2_tmp/probe_realschema2.py`（独立编写，不调用作者探针）；结果 `data/_eval_realschema2_tmp/probe_results.json`；日志 `logs/probe.log`；退出码 0（探针完整执行，发现的不匹配单独计数）：`PROBE_COMPLETE total_failures=23`。
- 探针覆盖：英文/缩写学历接收与拒绝边界、`MS Office`/`Master data`/`postdoctoral`/`Ms.`/`Boston MA`/`Boston, ma`/`, MA` 等州名边界、等级不一致 fail-closed、profile 级一致性、错误前缀白名单/未知前缀收敛、错误信封与 step 摘要无原文/PII、重试次数与失败审计字段。测试输入均为合成字符串（如 `Example University`），不含真实简历/PII。

| 探针组 | 总项 | 失败 | 说明 |
|---|---:|---:|---|
| P1-1 required_accept | 38 | 0 | 英/中/缩写学历接收（含 `MSc`、`M.S.`、`MA`、`MBA`、`Master of Science`、`PhD`、`BSc`、`Associate` 等） |
| P1-1 required_reject | 24 | 0 | 等级不一致与误命中拒绝（`MS Office`、`Master data`、`postdoctoral`、`Ms.`、非学位 `Master...` 等） |
| 州名 `MA` 边界 | 19 | **12** | `Boston MA`/`Boston, ma`/`boston ma`/`Boston,ma` 等被裸 `MA` 命中（详见第 3 节） |
| 额外召回观察 | 8 | **7** | 5 个未列出的 `Master of X` 专业名称 + `MS.`/`BS.` 带点缩写未命中 |
| profile 级（`_build_verified_profile`） | 12 | **4** | `MSc` 引文正常识别为 `master`；`MS Office`/`Master data`/`postdoctoral`/`Ms.` 等 fail-closed；失败 4 项均为州名边界（2 项本科被降 unknown、2 项硕士声明配本科引文 fail-open） |
| 错误摘要/前缀白名单 | 23 | 0 | 8 个已知前缀映射保持；`foo:`/`arbitrary_prefix:`/`resume_extract_failed_extra:`/`master:`/`FOO:`/`secret@...` → `RUN_FAILED`；已知前缀+未知码 → `prefix:RUN_FAILED`；空串 → `None` |
| 重试与失败审计 | 5 | 0 | 见下表 |
| **合计** | **129** | **23** | 全部 23 项失败均为学历州名边界（12）或额外召回（11，含 profile 4 项重复归类） |

重试审计 5 项（全部通过）：

| 用例 | 观察 |
|---|---|
| S1 两次 schema 失败（含合成 PII marker） | `requests=2`、`code=RESUME_EVIDENCE_SCHEMA_INVALID`、`tokens=300`；audit 仅 `failed/retry_count/retry_error_code/retry_error_summary`，`retry_count=1`；错误信封与 step 摘要均无 marker；step `resume_evidence` 含 `retry_count/retry_error_code/retry_error_summary`，无 `failed` 键 |
| S2 先 schema 失败、后 extra-sections 失败 | `requests=2`（重试上限 1 生效）、`code=RESUME_EVIDENCE_EXTRA_SECTIONS_FORBIDDEN`、`retry_count=1`、`retry_error_code=RESUME_EVIDENCE_SCHEMA_INVALID`；无 marker |
| S3 首次即 extra-sections 业务错误 | `requests=1`、`retry_count=0`、`retry_error_code=""`；不重试但仍带失败态审计 |
| S4 首次 LLM 返回非法 JSON（含 marker） | `requests=1`、`code=LLM_BAD_JSON`、`retry_count=0`；错误信封与 step 摘要无 marker |
| S5 API `_screening_view` 错误脱敏 | `resume_extract_failed:RESUME_EVIDENCE_SCHEMA_INVALID:简历证据输出格式不符合模板…`；无 marker、无模板名原文 |

## 7. 真实 `.env` 端到端复测状态

**未验收。** 本次未提供用户真实简历与 JD 路径，也未获得本次真实 LLM 费用授权；按边界要求：

- **未执行**任何真实 `.env` 调用，未读取/打印 `.env`、API Key、真实简历 PII；未虚构、下载或生成“用户简历”；未触碰/重启 8000 服务。
- 因此：**真实 `.env` 真实简历复测未验收；不得签收 P1-1 的端到端部分**。本报告仅确认自动化语义绑定、门禁与探针通过，不将 Mock 契约测试包装成真实端到端验收。
- 待 Lead 提供真实简历/JD 路径并给出本次真实 LLM 费用授权后，需按以下隔离方式补测并脱敏记录：使用 `--data-dir data/s4-spotcheck-<timestamp>/` 对同一份简历真实运行（不触碰 8000 服务）；仅记录 `llm_mode=real`、运行状态、经过节点（`extract-profile` 是否不再 `needs_manual_education`、是否进入 `match_draft`/`match-score`）、`total`、`match_report` 11 维是否存在、证据回验数量/结果、错误码；不打印/不记录简历原文、姓名、电话、邮箱等 PII。

## 8. 未验收项

- P1-1 真实 `.env` + 用户真实简历端到端复测（同上）：进入 `match-score`、11 维匹配报告、证据回验数量/结果、`total`、错误码均未验证。
- 真实 LLM 质量、时延、token 成本、超时/重试与稳定性未测试（本次零真实 LLM 调用）。
- 浏览器 E2E 本次未独立复跑。
- 真实数据库 `step_runs` 行级落库未单独起库核对；P2-3 证据为 handler 错误对象 + `_summarize_result` 实测 + `graph` 源码透传 + 既有全量测试。
- 干净 archive 仅跑 4 个关键测试文件 60 项；archive 内全量 702 项未运行（全量 702 证据来自工作树）。
- 州名 `MA` 边界与额外英语专业名称/带点缩写召回缺口未修复（P2 州名边界为重点遗留，额外召回为非阻塞观察）。
- S4 人工 golden 6–8 份/统计指标、S5 收口按既有口径不在本次范围；作者自报“探针 20/20”未被采纳为独立证据。

## 9. 清理与边界声明

- 临时物：`data/_eval_realschema2_tmp/`（干净 archive、探针脚本/结果/日志、密钥扫描脚本）在报告完成后清理；除本报告外不改工作树。
- 未修改任何源码/测试/配置/README/`.env`；未 commit/push/打 tag；未读取/打印 `.env`、API Key、真实简历 PII；未触碰 8000 服务。
- 最终建议：自动化复核**通过**（P0=0/P1=0；遗留 P2 州名边界、`README.md:30` 陈旧计数括注，以及非阻塞 P3 措辞/召回缺口）；**候选-2 整体建议记为“变更请求（暂缓最终签收）”**，唯一阻塞是 P1-1 真实 `.env` 端到端未验收，待补测后由 Lead 最终裁决。
