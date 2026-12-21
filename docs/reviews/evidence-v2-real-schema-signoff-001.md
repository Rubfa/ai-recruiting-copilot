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
3. 州名缩写 `MA`（Massachusetts）仅在城市/州名语境视为地址，不得作为硕士学位证据；无城市 `, MA`、`; MA`、`/ MA`、`(MA)`、`- MA`、`— MA`、`. MA` 等形态统一保守 fail-closed。

## 3. 非阻塞遗留（P2）

- **P2-01 新保守误伤**：`2018. MA Economics`、`2018 / MA Economics`、`2018; MA Economics`、`Economics (MA)` 等带年份/标点的学位语境在候选-5 下变为 `unknown`/`unverified=["degree_level"]`（fail-closed 方向，未违反冻结正例）。
- **P2-02 既有残余 fail-open**：`Bachelor of Science-MA`/`–MA`/`—MA`/`.MA`、`BS Computer Science.MA`、`Bachelor of Science\nMA`、`B.Sc. MA` 仍为硕士 True；父提交同左，非本候选引入。后续若提升召回须单独开候选并同步测试。
- 真实模型质量、真实外部服务（DeepSeek/Redis/MinIO/Milvus/BGE）全链路、真实用户简历、真实浏览器 E2E 仍未验收。

## 4. 证据链

- 独立复评报告：`docs/reviews/evidence-v2-real-schema-review-004.md`（独立评估者；逐项证据矩阵、独立全量 732 passed/215.30s、定向 58 passed/1.83s、check_docs PASS、diff-check rc0、模板 sha 一致、KILL 8 failed/50 passed、7 形态探针 `HARD_FAILURES=[]`）。
- Lead 门禁：全量 732 passed/214.62s、定向 58 passed、check_docs PASS、diff-check rc0、模板 sha 一致、7 形态探针通过。
- 候选 diff：`21d4369..a3e031b`，3 文件 +76/-16（`app/skills/scenario1.py`、`tests/test_evidence_v2_p0.py`、`README.md`），无旧断言删除/弱化、无 skip/xfail。

## 5. 后续

1. 真实 `.env` + 用户真实简历单份端到端抽查：待用户提供本机简历/JD 路径并授权单次真实 LLM 调用费用。
2. 性能 v2（后台任务/前端轮询）、结构梳理、测试卫生、`must_have_refs` 语义、既有 P2 残余与 S5 收口：另行派单，不混入本签收。
3. M4/M5 仍冻结，未启动。
