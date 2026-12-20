# 证据 v2 / S2（`resume-extract` Skill 落地）候选-2 独立复评（002）

- 日期：2026-12-20
- 复评人：evaluator-2（蓝军独立复评）
- 候选附注 tag：`evidence-v2-s2-candidate-2` → `56e9201`（父 `d05f6d5`；candidate-1 `f6e3980` 未动；S1 基线 `1df0b46`）
- 复评时 HEAD：`56e9201`；工作树 clean；未 push
- 写域：仅本报告；未改任何产品代码/测试/配置/文档；未读 `.env`、未联网；临时物仅在仓库内 `data/_eval_s2b_tmp/`，收尾已清理
- 结论词表：通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收

## 1. 结论摘要

**结论：通过。** P0=0，P1=0；P2=1（既有 `git archive` 换行符环境观察，非本次候选引入、不阻塞签收）；OBS=1（低风险加固建议：`basic_info.field` 纯空白仍被接受）。

| 复核项 | 结论 | 关键证据 |
| --- | --- | --- |
| P1-1 模板资产 LF 稳定 + sha/manifest 真源 | 通过 | `.gitattributes` 锁定 `app/skills/assets/** -text`；默认 `git archive` 资产 7557B / CRLF=0 / sha256 `559f4896…585b80` 与 manifest 一致；两种归档下 S2 测试均 31 passed |
| P1-2 `evidence_spans` = state 白名单（profile+dims+gate） | 通过 | `_final_referenced_spans` 与 `_aggregate_state` 同源；引擎探针 state 12 / DB 12 / report 10（多出 `major`、`skills` 两条 profile span）；API resume-009 DB 13 / report 11；无 catalog-only 落库 |
| P2-1 manifest 入参拒绝未知字段 | 通过 | `input_schema.additionalProperties=false`；带 `job` 校验报 `不允许的额外字段 'job'`，`registry.invoke` 返回 `INVALID_INPUT`；合法 4 键通过，LLM 请求不含 job |
| P2-2 覆盖缺口只审计不改分 | 通过 | 4 组独立探针：缺章/未验证引文/有效引文/extra-only 均按预期；`coverage_gap_count` 仅进 `evidence_meta` 与 `section_coverage`；篡改 section 文本 fail-closed |
| P2-3 `basic_info.field` 约束三处一致 | 通过（附 OBS） | 域名/模板/Prompt 一致；`.`、`:`、`\n`、`\r`、空串、65 字全部拒绝；纯空白 `" "` 仍被接受（OBS，见 §5） |
| P2-4 fallback `evidence_map` 不猜测维度 | 通过 | 未匹配 catalog / 跨 section span 均写 `slot=""`、`field=""`，不产生误导映射 |
| 测试只增不弱、范围不扩 | 通过 | diff 9 文件 +470/-38；S2 25→31；无 skip/xfail；无 docs/README/PROJECT_PLAN/settings/frontend/legacy/S3 改动 |
| 干净门禁 | 通过 | 全量 630 passed；m0 322 / m1 87 / m2 63 / m3 11；S2 31；scene1 8；golden strict PASS；check_docs PASS；diff-check rc0 |
| `git archive` 默认 CRLF 47 failed | 非阻塞发现（P2，既有） | 根因 `core.autocrlf=true` + `.gitattributes` 未覆盖 `config/personas/**`、`prompts/**`；父提交同样复现；`core.autocrlf=false` 归档定向 31 passed；详见 §4 |

## 2. 证据矩阵

| rule source | 对应文件/代码区域 | 验证方式 | 实际结果 | 结论 |
| --- | --- | --- | --- | --- |
| Lead-2 复核清单 P1-1；plan-002 §5.1/§8 | `.gitattributes`；`app/skills/assets/resume-template-v1.json`；`app/skills/manifests/resume-extract/manifest.json` | 工作树/默认 archive/`core.autocrlf=false` archive 三处 `wc -c`、CRLF、sha256 对比 | 三处均 7557B、CRLF=0、sha256 `559f489624ea992e4fbf671d5949e9812ae77858819b46e1b2a9d4d9d7585b80`；manifest 一致 | 通过 |
| Lead-2 复核清单 P1-2；plan-002 §5.4 | `app/engine/graph.py:452` `_final_referenced_spans`、`:489` `_aggregate_state`、`:1239-1241` 落库调用；`app/core/db.py:695` `save_evidence_spans` | 引擎 PII 样本 + resume-009 API 探针；state/report/DB 三集合对比；catalog-only span 检查；重复 save | 引擎：state 12、DB 12、report 10，`stored_minus_refs=["major","skills"]`，catalog-only 落库 0，二次 save 新增 0；API：report 11、DB 13，多出 `major`/`skills`，引用/偏移/sha 全匹配 | 通过 |
| Lead-2 复核清单 P2-1；plan-002 §5.1 | `app/skills/manifests/resume-extract/manifest.json:20-26`；`tests/test_evidence_v2_s2.py` | 直接 `validate_payload` + `registry.invoke` 带/不带 `job`；探针记录 LLM 请求内容 | 带 `job`：`INVALID_INPUT`，信息 `$: 不允许的额外字段 'job'`；合法 4 键成功；LLM messages 不含 job 与 job 秘密值 | 通过 |
| Lead-2 复核清单 P2-2；plan-002 §5.1 | `app/services/resume_evidence.py:158` `validate_section_coverage`、`:225` `_coverage_gaps`、`:462/:474` 元数据写入 | 独立四场景探针：仅技能清单缺槽位、有引文未验证、有效引文、extra-only；section 文本篡改 | absent→`gap_count=1`；unverified→`gap_count=1` 且 `catalog_len=0`；verified→`gap_count=0`；extra-only→`gap_count=0`；篡改→`RESUME_EVIDENCE_COVERAGE_INVALID`；kit 50 份 `gap_total=0` | 通过 |
| Lead-2 复核清单 P2-3；plan-002 §5.1 | `app/domain/resume_evidence.py:104` `BasicInfoItem`；模板 `field_constraints`；`prompts/resume-extract.jinja2:17` | 探针构造 9 组 field + 模板/Prompt/manifest 比对 | 有效名/64 字通过；`邮箱.主`、`邮箱:主`、`a\nb`、`a\rb`、空串、65 字全部 rejected；纯空白 `" "` 被接受（OBS-1）；三处口径一致 | 通过（附 OBS） |
| Lead-2 复核清单 P2-4 | `app/engine/graph.py` fallback 映射逻辑 | 独立探针：未匹配 catalog 的 span、跨 section span | `{section_id:"sec-pub", section_label:"论文专利", slot:"", field:""}`；越界 span 全空；不猜维度 | 通过 |
| Lead-2 复核清单（测试/范围） | 9 文件 diff；`tests/test_evidence_v2_s2.py` | `git diff --name-only d05f6d5 56e9201`；测试 diff 逐行审查 | 仅 9 文件 +470/-38；无 skip/xfail、无删弱断言；旧断言被更强的 state 白名单断言替换 | 通过 |
| 50 份解析套件 | `tests/fixtures/resume_parse_kit.json`；`app/services/resume_evidence.py:392` | MockProvider 顺序跑 50 份 | 50/50 ok；evidence 1327、unverified 0、sections 280、extra 1（仅 007 fallback `["其他"]`）；失败 [] | 通过 |
| resume-009 真实 PDF | `data/_synthetic_resume_kit/resumes/resume-009-strong.pdf`；API `/api/upload` + `/api/screen` + `/api/applications/{id}/decision` | TestClient + MockProvider 独立端到端 | 201/200/200；refs 11、dim 10（d08/d09 optional 缺，10 个维度 id）、evidence_map 59、verified 46、unverified 0；DB spans 13（多 `major`/`skills`）；step_runs 8；PII 泄漏 [] | 通过 |
| 审计隐私 | `app/engine/step_recorder.py:295-370` | 引擎/API 探针读取 step_runs 检查 | 无 quote/items/原文/PII 键；仅元数据 | 通过 |
| 仓库/工作树 | git | `compileall`、全量/合同/定向测试、golden、check_docs、diff-check | 见 §3 | 通过 |

## 3. 独立门禁

环境：项目 `.venv`；`TMP`/`TEMP`/`TMPDIR` 指向仓库内 `data/_eval_s2b_tmp/tmp`；`LLM_*`/`REDIS_URL`/`MINIO_*`/`MILVUS_*`/`BGE_*`/`MIANSHIYA_*` 显式清空；未读 `.env`。

| 检查 | 实测结果 | 判定 |
| --- | --- | --- |
| `python -m compileall app scripts` | rc=0 | 通过 |
| 全量 `pytest -o addopts="" -q`（工作树） | **630 passed, 1 warning**，176.38s（唯一 warning 为既有 fitz FutureWarning） | 通过 |
| S2 定向 `tests/test_evidence_v2_s2.py` | 31 passed，2.47s | 通过 |
| M0 合同 `-m m0_contract` | 322 passed，308 deselected，50.58s | 通过 |
| M1 合同 `-m m1_contract` | 87 passed，543 deselected，17.58s | 通过 |
| M2 合同 `-m m2_contract` | 63 passed，567 deselected，49.99s | 通过 |
| M3 合同 `-m m3_contract` | 11 passed，619 deselected，7.29s | 通过 |
| `tests/test_scene1_contract.py` | 8 passed，1.77s | 通过 |
| `scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| `scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | 通过 |
| `git diff --check 1df0b46 HEAD` | rc=0，无输出 | 通过 |
| `git status --short` | 空（报告落盘前） | 通过 |

干净快照：

| 快照 | 命令/场景 | 实测结果 | 判定 |
| --- | --- | --- | --- |
| 默认 archive | `git archive 56e9201` 解包后跑 `tests/test_evidence_v2_s2.py` | 资产 7557B / CRLF=0 / sha 一致；**31 passed**，2.63s | 通过 |
| 默认 archive | 同快照全量 `pytest -o addopts="" -q` | **47 failed, 583 passed**，175.08s；失败均为 `PERSONA_TAMPERED` 及下游（见 §4） | 非阻塞发现（既有） |
| 禁转换 archive | `git -c core.autocrlf=false archive 56e9201` + S2 | **31 passed**，3.21s | 通过 |
| 禁转换 archive | 同快照定向 `tests/test_m2_personas.py` + `test_kill_child_process_then_resume_new_process_idempotent` | **31 passed**，8.82s | 通过 |

## 4. 默认 `git archive` 47 failed 的根因与严重度判定

**根因（已独立复现）**：候选-2 的 `.gitattributes` 只新增 `app/skills/assets/** -text`，保护了模板 JSON；但仓库 `core.autocrlf=true`，`config/personas/**` 与 `prompts/**` 未设 `-text` / `eol=lf`，默认 `git archive` 会把这两类资产转成 CRLF（例：`personas/friendly_hr/persona.md` 653B→662B，9 个 CRLF；prompt 2695B→2731B，36 个 CRLF）。人设加载按 manifest 哈希校验字节，于是 `PERSONA_TAMPERED` fail-closed，进而连锁导致 interview persona、config-sync、子进程未就绪等 47 个失败；`583 passed` 中其余全部正常。

**是否本候选引入**：不是。在父提交 `d05f6d5` 上同样构造默认 archive，`tests/test_m2_personas.py::test_three_persona_packages_loaded_and_hashes_reproducible` 直接失败于 `PERSONA_TAMPERED: personas/strict_tech_director/persona.md 与 manifest 声明哈希不一致`；父提交 `.gitattributes` 连模板资产都未保护（CRLF=345）。候选-2 未新增该问题，也未扩大它。

**严重度判定**：**P2 非阻塞发现（既有环境/仓库配置问题）**，不阻塞 S2 签收；但「默认 `git archive` 全量绿」目前仍是**未验收**状态，不能对外宣称任意 Windows 归档/克隆全量通过。建议后续单独立 infra 切片：在 `.gitattributes` 为 `config/personas/**`、`prompts/**`、`app/skills/assets/**` 等哈希/资产文件加 `-text`（或统一 `eol=lf`），并补一条「干净 archive 全量」门禁；不要把它塞进 S2 功能候选掩盖范围。

## 5. 独立探针（S2b）关键结果

探针：`data/_eval_s2b_tmp/probe_s2b.py`（只读代码、独立临时 DB/配置副本/隔离 env；未读 `.env`），输出 `probe_s2b.json`，收尾清理。

- **静态/契约**：SKILLS 8 个（含 `resume-extract`）；`prompt_version=resume-extract@v0.1`；asset sha 与 manifest 一致；`input_schema.additionalProperties=false`；带 `job` 校验/调用均拒绝；Prompt 渲染成功；字段约束位于 Prompt line 17。
- **`basic_info.field` 边界**：有效值、64 字通过；`.`、`:`、`\n`、`\r`、空串、65 字全部拒绝。**OBS-1**：纯空白 `" "` 目前通过（`len=1` 且不含禁用字符），会产生 `basic_info. ` 这类弱语义字段段；不影响契约/安全，建议下一小切片在 `BasicInfoItem.field` 加 `strip()` 或 `\S` 校验并补一条负例。
- **覆盖缺口**：`## 技能清单` 仅缺槽位 → `coverage_ok=true, gap_count=1 (known_section_all_slots_absent)`；有引文但未验证 → `gap_count=1 (known_section_no_verified_evidence), catalog_len=0`；有效引文 → 0；extra-only → 0；同长篡改 section 文本 → `RESUME_EVIDENCE_COVERAGE_INVALID`。缺口只进审计，不动分数/覆盖守恒。
- **fallback 映射**：未匹配 catalog 的 span → `slot="" field=""`；跨 section span → 全空；`catalog_dimension_map=[]`。
- **50 份套件**：50/50 ok；仅 `resume-007-edge-short.docx` 走 `其他` fallback；1327 条 evidence 全部 verified；280 sections；extra 1。
- **引擎（合成 PII 简历）**：`evidence_ids` 12 条（profile 3 + dims 9），`report.evidence_refs` 10 条（dims 9 + 门禁 1），差集 2 = `major`、`skills`；DB 落 12 条 = state 白名单；catalog-only 落库 0；二次 save 新增 0。
- **API resume-009 PDF**：上传/筛选/HR 决策 201/200/200；report refs 11、dims 10、evidence_map 59、verified 46、unverified 0；DB 13 条（含 `major`、`skills`），引用/偏移/sha 全匹配；节点顺序 8 个（`ingest_parse → extract_profile → hard_filter → match_draft → evidence_verify → aggregate_score → blue_team_reflect → hr_gate`）；`match_draft` 调用 `resume-extract` + `match-score@v0.1`；step_runs 无 PII/quote 泄漏；幂等补写由 `tests/test_evidence_v2_s2.py:1472` 覆盖并通过（本轮另复验 resave=0；未重复做 API 故障注入）。
- **范围**：`d05f6d5..56e9201` 仅 9 文件；无 S3/legacy/settings/README/docs/前端改动。

## 6. 未验收边界

- 真实 LLM（非 Mock）下 `resume-extract` 的抽取质量、证据命中率/错位率/重复率、时延 p95 与 token 成本：S2 探针全部走 MockProvider，归 S4 真实对比验收；本轮**未验收**。
- 默认 `git archive` / 新 Windows 克隆全量绿：受既有 CRLF 环境问题影响，**未验收**（见 §4，P2 非阻塞）。
- 非 Windows/CI 归档行为、并发/50 份并行压测、S3 闭卷打分与 S4 真实 A/B：不在 S2 范围，**未验收**。
- 本轮未改产品代码/测试/文档；报告仅记录独立复评证据，是否签收 tag 由 Lead-2 决定；`data/_eval_s2b_tmp/` 已清理，未触碰 Lead-2 目录。

## 7. 签收建议

建议 Lead-2 按 candidate-2（`56e9201`）签收 S2，并保持以下口径：功能/契约/门禁/测试范围均通过；既有默认 archive CRLF 问题作为 P2 追踪到独立 infra 项（不阻塞 S2，但在修复前不得宣称默认 archive 全量绿）；纯空白 field 作为 OBS 留待后续小切片加固。
