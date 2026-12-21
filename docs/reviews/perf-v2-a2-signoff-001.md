# A2 异步筛选任务队列 · 签收记录 001

- 签收范围：性能 v2 阶段 1 的 **A2**（`screening_jobs` 异步队列、创建/HR 决策 202 契约、状态矩阵、取消/重试、前端排队/阶段/生成中）；A1 预算可观测性已并入 `main`（`e91fe6b`）；A3 优化与 B 结构梳理未开始。
- 代码基线：`feature/perf-v2-a2 @ 7a77f80`（附注 tag `perf-v2-a2-candidate-2`）。
- 签收文档基线：本文件所在提交；此前文档提交 `fce88f2`（归档自动化复评 002）、`3abeb53`（真实 `.env` E2E 记录 + runbook §8）、`0f2e258`（归档真实 E2E 复评 001 + 关闭证据披露 P2）。
- 独立复评：
  - 自动化：`docs/reviews/perf-v2-a2-review-001.md`（变更请求，已由候选-2 关闭）→ `docs/reviews/perf-v2-a2-review-002.md`（**通过**，P0=0/P1=0/P2=1：全量 909 passed、A2 定向 27 passed、Playwright 13 passed/1.5m、check_docs/typecheck/build 通过）。
  - 真实 `.env` 端到端：`docs/reviews/perf-v2-a2-real-e2e-001.md` 由独立评估者只读复核，`docs/reviews/perf-v2-a2-real-e2e-review-001.md` 结论**通过**（P0=0/P1=0/P2=4），真实场景为 `app-a2e2e-001`（取消→重试→`awaiting_hr`/报告 200）与 `app-a2e2e-002`（运行中取消→`cancelled`、详情/列表一致、无半成品行），重复 POST 409 `SCREENING_EXISTS`；真实服务 `mode=real`/`llm_mode=real`、Redis L2 enabled、`step_runs` 全 `mode=real`、app-001 7 次 LLM 调用合计 84,177 tokens，仅 `hr_gate interrupted`（人工门正常语义）。真实摘要与脱敏断言见该记录，**未打印/未提交 `.env`、Key 或真实简历正文**。
- P2 处置（均非阻塞）：
  - 自动化 P2：`app/core/db.py::delete_retryable_screening_run` 自身缺可交付终态 guard（当前唯一调用路径有前置 guard）——保留为后续小候选，不阻塞签收。
  - 真实 E2E P2-1/P2-2/P2-3/P2-4 已在 `3abeb53`、`0f2e258` 证据记录中关闭：披露 `e2e_result.json` 取错嵌套层/列表键、app-001 首轮/重试响应未落盘；披露本地 `summary.json` 保留证据引文与 `doc_id`（仅本地 gitignored）及 PII 扫描范围；补充 app-001/app-002 `step_runs` 行数口径、失败任务重试与 LLM 调用进行中取消未验收；说明本地摘要字段 `app1_llm_step_count` 口径。
- 真实 `.env` E2E 的已知环境边界（如实披露，不包装为完整真实环境验收）：本次隔离启动器在 `.env` 加载后置空 MinIO 端点（`object_store.backend=local/fallback=true`），RAG 为显式 hash 降级（`rag.degraded=true, embedding_backend=hash, reranker_backend=hash, indexed_count=0`）；原因与启动口径见 `perf-v2-a2-real-e2e-001.md` §5 与 `perf-v2-a2-runbook-001.md` §8。
- **未验收边界**：阶段 1 队列时延 SLO 的多样本 P50/P95（仅 1 个入队样本 7.2ms）、多 worker 并发、启动恢复/强杀租约恢复实跑、真实浏览器 UI 取消/重试走查、失败任务（error）后的真实重试、LLM 调用进行中取消、MinIO 真实对象写入、BGE-M3/Milvus 真实 RAG、HR 决策/题单/面试真实链路、A3 与 B 线优化；真实 LLM/真实外部服务完整验收仍按项目既有口径标记**未验收**。
- **合并状态**：`feature/perf-v2-a2` 已 push 并通过复评（`perf-v2-a2-accepted` 附注标签指向本签收提交）；按 AGENTS“新功能分支先行”规则，**尚未合并 `main`**，合并仍待用户明确确认；`main` 当前为 `e91fe6b`（A1 已合入）。
