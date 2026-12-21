# 证据链 v2 真实 Schema 修复签收（候选-5）

- 日期：2026-12-21（Asia/Shanghai）
- 签收人：Team Lead（lead）
- 候选代码基线：`a3e031b92a1ef9b2b03e1d9bea1efb0cf8fd525a`（`evidence-v2-real-schema-candidate-5`，父 `21d4369`，已推送 GitHub）
- 复评报告：[`docs/reviews/evidence-v2-real-schema-review-004.md`](evidence-v2-real-schema-review-004.md)
- 签收范围：**候选-5 的学历州名/分隔符边界修复与自动化门禁**；不包含真实 `.env` + 用户真实简历端到端验收。

## 1. 结论

| 项目 | 结论 |
| --- | --- |
| 候选-5 自动化复评（P0/P1） | 通过：P0=0、P1=0（独立评估者建议在冻结口径下签收） |
| 全量自动化回归 | 通过：732 passed, 1 warning（既有 fitz FutureWarning），0 failed / 0 skipped |
| 定向证据链测试 | 通过：`tests/test_evidence_v2_p0.py` 58 passed |
| 冻结契约与禁改范围 | 通过：模板 sha256 `559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80` 不变；16 节点/23 边、schema、config、评分公式、前端 UI 未动 |
| 独立探针 | 通过：7 种分隔符（`,`、`;`、`/`、`()`、`-`、`—`、`.`）硕士全部 fail-closed、本科全部命中；冻结正例（`MA Linguistics`、`MA in Economics`、`MA Digital Media`、`BA, MA`、`MA, Boston, MA`）保持硕士 True |
| 测试敏感性（KILL） | 通过：临时副本回退 `scenario1.py` 后新增测试 8 failed / 50 passed |
| 真实 `.env` + 用户真实简历 E2E | **未验收**（缺用户本机简历/JD 路径与单次真实 LLM 费用授权） |
| 真实浏览器 / UI E2E | **未验收**（本候选未改 UI） |

## 2. 冻结口径确认

1. `MA Linguistics`、`MA in Economics`、`MA Digital Media`、`BA, MA` 判为硕士（Master of Arts 学位语境），不收紧为 fail-closed。
2. `BA (Hons), MA`、`B.A. (Hons), MA`、`B.E., MA` 保持保守/fail-closed，不要求提升召回，不得重新引入 fail-open。
3. 州名缩写 `MA`（Massachusetts）仅在城市/州名语境视为地址，不得作为硕士学位证据；本次测试的 7 种声明形态（`Bachelor of Science` 后接 `, MA`、`; MA`、`/ MA`、`(MA)`、`- MA`、`— MA`、`. MA`）统一保守 fail-closed。**该表述仅覆盖本次实测的 7 种形态，不构成对全部分隔符/标点变体穷尽的背书**；未覆盖的既有变体见 P2-02。

## 3. 非阻塞遗留（P2）

- **P2-01 新保守误伤**：`2018. MA Economics`、`2018 / MA Economics`、`2018; MA Economics`、`Economics (MA)` 等带年份/标点的学位语境在候选-5 下变为 `unknown`/`unverified=["degree_level"]`（fail-closed 方向，未违反冻结正例）。
- **P2-02 既有残余 fail-open**：以下写法在候选-5 与父提交 `21d4369` 均仍为硕士 True（本科 False），父提交同左、非本候选引入，不在本次声明的 7 种形态内：
  - 无空格/带空格连字符与破折号：`Bachelor of Science-MA`、`–MA`、`—MA`、`Bachelor of Science- MA`、`– MA`、`— MA`；
  - 标点/缩写邻接：`.MA`、`: MA`、`| MA`、`BS Computer Science.MA`、`BS Computer Science: MA`、`(Hons) MA`、`) MA`、`B.Sc. MA`；
  - 换行/不可见空白：`Bachelor of Science\nMA`、`\nMA`、`Science\xa0MA`。
  - 后续若修这一类，建议用“左邻否定字符类”一次性覆盖而不是继续枚举分隔符，单独开候选并同步测试；本签收不重开候选-5。候选-6 可验收断言：上列每条 `_degree_quote_matches(DegreeLevel.MASTER, q) is False`，且 `BS Computer Science: MA` 本科 True、硕士 False（直接匹配 + profile 两级回归 + KILL 敏感性）。
- 真实模型质量、真实外部服务（DeepSeek/Redis/MinIO/Milvus/BGE）全链路、真实用户简历、真实浏览器 E2E 仍未验收。

## 4. 证据链

- 独立复评报告：`docs/reviews/evidence-v2-real-schema-review-004.md`（独立评估者；逐项证据矩阵、独立全量 732 passed/215.30s、定向 58 passed/1.83s、check_docs PASS、diff-check rc0、模板 sha 一致、KILL 8 failed/50 passed、7 形态探针 `HARD_FAILURES=[]`）。
- Lead 门禁：全量 732 passed/214.62s、定向 58 passed、check_docs PASS、diff-check rc0、模板 sha 一致、7 形态探针通过。
- 候选 diff：`21d4369..a3e031b`，3 文件 +76/-16（`app/skills/scenario1.py`、`tests/test_evidence_v2_p0.py`、`README.md`），无旧断言删除/弱化、无 skip/xfail。

## 5. 后续

1. 真实 `.env` + 用户真实简历单份端到端抽查：待用户提供本机简历/JD 路径并授权单次真实 LLM 调用费用后，按 §6 最小 runbook 执行并回填脱敏记录。
2. 性能 v2（后台任务/前端轮询）、结构梳理、测试卫生、`must_have_refs` 语义、既有 P2 残余与 S5 收口：另行派单，不混入本签收。
3. M4/M5 仍冻结，未启动。

## 6. 真实 E2E 最小 runbook（待用户提供路径与费用授权后执行）

前置：本机 `.env` 为真实配置（`LLM_MODE=real` 等）；**不读取、不打印 `.env`、Key 或真实简历原文**；单一简历 + 单一 JD + 单次 `--decision 待定` 控成本；数据写入隔离目录 `data/_real_e2e_<timestamp>`（写入 `recruit.sqlite`/`checkpoints.sqlite`，不得 `git add`）；不提交真实简历/PII/生成库。参数口径：`--jd` 须为 JD JSON 文件（顶层对象，与金标 `tests/fixtures/golden/jd-ai-agent/jd.json` 同结构）；`--resume` 传一份本机简历（`screen` 该参数可重复，本抽查只传一份）；`--data-dir` 相对路径按当前目录解析。

```powershell
.venv\Scripts\python.exe -m app.cli screen `
  --jd <本机 JD 文件路径> `
  --resume <本机简历文件路径> `
  --decision 待定 `
  --reason "证据链 v2 真实端到端抽查" `
  --data-dir data/_real_e2e_20261221 `
  --json
```

脱敏回填字段（只允许写入以下元数据，不落原文/quote/PII/Key）：执行时间与耗时、`mode`/`model`（须为 `real`/真实模型，禁止静默回落 Mock）、LLM 调用次数与 token（如可得）、`total`/decision、`report_json` hash、证据条数与去重结果、`step_runs` 中真实/确定性节点 mode 计数与 prompt_version/prompt_hash、`parser_backend`、`rag_status`/降级状态、失败或回退时显式错误码。

脱敏断言（回填时必须逐条确认，任一不成立则该次记录作废）：
1. 回填记录只含元数据/计数/sha256，不含候选人姓名、电话、邮箱、住址、quote 原文等任何 PII；
2. 不粘贴、不打印 `.env`、API Key 或 Authorization 头；
3. `git status --short` 不出现 `data/_real_e2e_*`、真实简历或生成库（隔离目录未入库）；
4. 若报告体自身含候选人 PII 字段，仅记录其 hash 并标注 `pii_in_report=<true/false>`，不抄录原文。

回填模板（复制到 `docs/reviews/evidence-v2-real-schema-real-e2e-001.md` 后填值；`___` 为待填占位，尖括号内为禁止写入的内容说明）：

```markdown
### 真实简历单份抽查（脱敏记录）

- 执行时间（Asia/Shanghai）：YYYY-MM-DD HH:MM
- 墙钟耗时 / 到 hr_gate 耗时：___s / ___s
- mode / model：real / ___
- LLM 调用次数 / token：___ / ___
- total / score_status / decision_suggestion：___ / ___ / ___
- 单次 HR 决策：待定
- report_json sha256：___
- 证据条数 / 去重后条数：___ / ___
- step_runs 节点 mode 计数（real/mock/fallback）：___ / ___ / ___
- parser_backend / rag_status：___ / ___
- 错误码 / 回退说明：无 / ___
- 脱敏断言：①仅元数据与 hash、无 PII/quote/Key：是；②data/_real_e2e_* 未入库：是；③report PII 命中（pii_in_report）：___
```

判定门：若 mode/model 非真实或出现静默 Mock 回退，直接判不通过；若真实调用失败，按显式错误记录并保留未验收边界，不得以 Mock 结果替代。完成后新增脱敏记录 `docs/reviews/evidence-v2-real-schema-real-e2e-001.md`，并回填 README 的 S4 状态与签收 tag 链接。
