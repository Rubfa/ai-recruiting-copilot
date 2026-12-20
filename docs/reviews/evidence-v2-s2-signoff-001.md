# 证据 v2 / S2（`resume-extract` Skill 落地）签收记录（001）

- 日期：2026-12-20
- 签收人：lead-2（执行 Lead）；独立复评：evaluator-2（`docs/reviews/evidence-v2-s2-review-002.md`）
- 候选附注 tag：`evidence-v2-s2-candidate-2` → `56e9201`（父 `d05f6d5`；candidate-1 `f6e3980` 未动；S1 基线 `1df0b46` → 签收 `4b1c41d` 前序 `284acb3` 文档）
- 结论：**通过并签收 S2**（复评 P0=0 / P1=0 / P2=1 既有环境观察 / OBS=1 低风险加固；均不阻塞 S2 签收）；允许在 S2 基线上按 lead 派单启动 S3。S3/S4 仍未实施，M3 用户验收代码基线 `8e1d3be` 不动；未 push。

## 1. 交付与修复范围

S2 在 `match_draft` 开头落地可插拔 `resume-extract` Skill 与固定模板抽取，不新增图节点（16 节点冻结不变），不改 `match-score@v0.1` 运行时与前端、不写 legacy / `match_evidence.mode` / settings / `.env`。

- `resume-extract` Skill：manifest（order=8、purpose=`resume_extract`、`resume-extract@v0.1`、`input_schema.additionalProperties=false`）、SKILL.md、Prompt `prompts/resume-extract.jinja2`、handler 与输入感知 MockProvider；输入固定 `doc_id + 章节脱敏切片 + template_schema`，不含 job、不传整篇原文。
- 模板资产：`app/skills/assets/resume-template-v1.json`（7557B，LF，sha256 `559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80` 与 manifest 一致）；`.gitattributes` 增 `app/skills/assets/** -text` 锁定换行。
- 领域模型与校验：`ResumeEvidenceBundle` 等 Pydantic 模型；章节内双视图回验、覆盖守恒、字段枚举、字段级 quote/offset 回填；证据 ID 保持 `ev:{doc_id}:{field}:{start}:{end}`；`basic_info.field` 约束 `^[^.:\r\n]+$`（min1/max64）；覆盖缺口只进审计不改覆盖/评分。
- 落库与审计：`evidence_spans` 只落最终 state 白名单 span（`profile.source_spans + gate + dims` 去重，`INSERT OR IGNORE` 幂等；`report.evidence_refs` 仍只 dims+gate，catalog-only 不落库）；`step_runs` 仅白名单元数据（版本/hash/计数/回验结果/错误/latency/tokens/`coverage_gap_count`），不落 items/quote/原文/PII；`report_json` 仅加法元数据。
- 复评 001 后的返修：P1-1 模板 CRLF/sha（`.gitattributes`）；P1-2 补齐 profile 白名单 span 落库（`_final_referenced_spans` 与 state 同源）；P2-1 manifest `additionalProperties=false`；P2-2 已知类别覆盖缺口检测；P2-3 模板字段约束三处一致 + manifest sha 同步；P2-4 未匹配 catalog 的 fallback 映射置空 slot/field 不猜维度。

## 2. 独立门禁与证据矩阵

Lead-2 独立复跑（工作树 `56e9201`，TMP/TEMP/TMPDIR 仓库内，日志 `data/_lead_s2_gate/` 与 `data/_lead_s2b_gate/`，已清理临时快照/工作目录）：

| 检查 | 实测结果 | 结论 |
| --- | --- | --- |
| `python -m compileall app scripts` | rc=0 | 通过 |
| 全量 `pytest -o addopts="" -q` | **630 passed, 1 warning**（167.59s，唯一 warning 为既有 fitz FutureWarning） | 通过 |
| 合同计数 | m0 322 / m1 87 / m2 63 / m3 11 passed | 通过 |
| S2 定向（9 文件） | 207 passed（20.86s）；`tests/test_evidence_v2_s2.py` 31 项（17 测试函数含参数化） | 通过 |
| `validate_golden.py --strict` | PASS（3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0） | 通过 |
| `check_docs_consistency.py` | PASS（6 份文档口径一致） | 通过 |
| `git diff --check` | rc=0 | 通过 |
| 干净 `git archive 56e9201` 资产 | 7557B / CRLF=0 / sha `559f4896…585b80` 与 manifest 一致；快照 `test_evidence_v2_s2.py` **31 passed**（3.19s） | 通过 |
| 50 份解析套件 | 50/50 ok；evidence 1327、unverified 0、sections 280、extra 1（仅 `resume-007-edge-short.docx` → `其他`） | 通过 |
| `resume-009` API 端到端（Mock） | 7 节 / verified 46 / unverified 0 / report refs 11 / DB spans 13（多 `major`、`skills` 两条 profile 白名单）/ `refs_minus_stored=[]` / 13 条去重 / `step_runs` 12 / PII 泄漏 [] | 通过 |
| state 白名单 vs 落库 | 引擎探针 state 12 = DB 12（report 10，多 `major`/`skills`）；catalog-only 落库 0；重复 save 新增 0（幂等 + FK 测试） | 通过 |
| P2-1..4 / 测试边界 | 带 `job` 被拒且 LLM 请求无 job；覆盖缺口四场景只审计；非法 field 拒（`.`/`:`/`\n`/`\r`/空串/65 字）；fallback slot/field 空；断言只增不弱、无 skip/xfail | 通过 |

**12 vs 13 算术核对**：候选-1 `resume-009` `evidence_refs=11 / span_rows=11 / verified=46`；候选-2 `refs=11 / span_rows=13 / verified=46`，**没有新增 ref**。11 条 refs = `degree_level` 门禁 1 + `d01–d08`、`d10`、`d11` 共 10 个维度 span（`d09` 为 optional_missing 无 span）；13 = 11 + profile 白名单 `major`、`skills` 2 条。复评 001 所述“state 12 vs refs 10、缺 `major:67:93` / `skills:310:360`、落库 12”对应 PII 简历路径（PII refs=10 → span 12）；`resume-009` 因 refs=11 故为 13。未为凑数增删 span，13 条去重完整，P2-3 未改变 `resume-009` 证据集与 verified 数。

evaluator-2 独立复评（`evidence-v2-s2-review-002.md`）：full **630 passed** 176.38s、S2 31、m0/m1/m2/m3 322/87/63/11、scene1 8、golden/check_docs/diff PASS；默认与 `core.autocrlf=false` archive S2 均 31 passed；50 套件 50/50；`resume-009` refs 11 / DB 13；`PERSONA_TAMPERED` 默认 archive 47 failed 经父提交复现判定为既有 P2 非阻塞；OBS-1 `basic_info.field` 纯空白 `" "` 仍被接受（低风险加固）。

## 3. 非阻塞发现与未验收边界

- **P2 既有环境问题（不阻塞 S2）**：`core.autocrlf=true` 且 `.gitattributes` 未覆盖 `config/personas/**`、`prompts/**` 时，默认 `git archive`/新 Windows 克隆会将人设/Prompt 转 CRLF，导致 manifest 哈希校验 `PERSONA_TAMPERED` 并连锁 47 failed / 583 passed；父提交 `d05f6d5` 同样复现，非 S2 引入。修复归属后续独立小提交（S3 小提交或 S5）：为 `config/personas/**`、`prompts/**` 等哈希资产加 `-text` 并补干净 archive 门禁，**不得改 prompt/persona 内容或 hash 语义**；修复前不得宣称默认 `git archive` 全量绿（worktree 与 `git -c core.autocrlf=false archive` 为已验证口径）。
- **OBS-1**：`basic_info.field` 纯空白仍通过校验（如 `" "`），低风险，后续小切片加 `strip()`/`\S` 约束并补负例。
- **未验收边界**：真实 LLM（非 Mock）下 `resume-extract` 抽取质量/证据命中率/错位率/跨维重复率/时延 p95/token 成本 → S4 实测；默认 `git archive` 全量绿（见上）；非 Windows/CI 归档行为；并发/50 份并行压测；`match-score@v0.2`、`repair-evidence@v0.2`、`evidence-audit`、四处共享校验、golden 维度级标注等 S3–S4 未实施；前端未改（本轮无前端验收）。

## 4. 签收决定

- 按候选 `56e9201`（`evidence-v2-s2-candidate-2`）签收 S2，签收标签 `evidence-v2-s2-accepted` 指向本记录所在提交。
- 保留 `evidence-v2-s2-candidate-1`（`f6e3980`）、`evidence-v2-s2-candidate-2`（`56e9201`）、S1 标签（`evidence-v2-s1-accepted` / candidate-1/2）与 M3 基线 `8e1d3be` 不动。
- S3 仅在 lead 正式派单后由 coder-2 实施；不 push、不改 `.env`、不触碰 8000 进程、M4 继续冻结。
