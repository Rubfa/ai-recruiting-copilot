# 性能 v2 W5（B 线结构重构）阶段证据说明

- 分支：`feature/perf-v2-post-a2`
- 状态：**部分完成；B3 拆分与 B4 前端拆分未开始，整体未验收**。

## 已完成

### B1 共享 helper 合并

- `_render_prompt` → `app/core/prompting.py::render_prompt` / `PromptRenderer`；`scenario1.py`、`scenario2.py` 保留模块级 `_render_prompt` 别名并动态读取各自 `_PROMPT_LOADER`，测试 monkeypatch 能力不变。
- `_sha256_text` → `app/core/hashing.py::sha256_text`；`config_store.py`、`personas.py` 以别名导入。
- `_clean_state` → `app/engine/state_utils.py::clean_interrupt_state`；`service.py`、`interview_service.py` 以别名导入。
- 验证：相关契约测试 246 passed；grep `app/` 不再存在 `def _render_prompt` / `def _sha256_text` / `def _clean_state` 重复定义。

### B2 拆分 `_make_nodes` + 拓扑快照

- 节点按组移入 `app/engine/nodes/`：`ingestion.py`（ingest/extract/hard_filter/辅助终态）、`matching.py`（match/evidence_verify/repair/aggregate/blue_team）、`hr.py`（hr_gate）、`questions.py`（question_gen/validate/supplement/lock/persist）；公共依赖与 helper 移入 `common.py`。
- `app/engine/graph.py` 仅保留 `EngineDeps`/常量再导出、`_make_nodes` 聚合、路由函数与 `StateGraph` 装配，约 220 行（目标 ≤500）。
- 新增 `tests/test_graph_topology_snapshot.py`：冻结 16 节点清单、固定边、条件分支名与 8 个路由函数矩阵；3 passed。
- 注意：`matching.py` 约 600 行（含公共 helper 与 5 个节点），未达到“单节点模块 ≤450 行”的拆分粒度；`common.py` 约 540 行。该项需后续继续细分，当前不宣称满足全部 B2 行数判据。

### B3 前置：路由快照

- 新增 `tests/test_routes_snapshot.py`：冻结 FastAPI 路由表（路径/方法/name/顺序，共 37 条）以及未知 `/api/*` 404 信封与无前端构建时 SPA 回退 503；2 passed。
- `app/api/app.py` 仍为 2244 行，**尚未拆分**到 `app/api/routes/*` 与 `app/api/common.py`，不满足 B3 的 `app.py ≤350`、单 route ≤500 判据。

## 未完成 / 未验收

- B3：`create_app` 路由拆分、公共函数抽到 `app/api/common.py`、避免循环 import；需在既有路由快照下逐域迁移并跑全量 + 前端构建 + E2E。
- B4：前端视图拆分（`ReportDetailView` / `InterviewReportView` / `InterviewRoomView` / `QuestionSetDetailView` / `CandidatesView`）完全未开始。
- 前端 `npm run typecheck/build`、Playwright 全量 E2E、`zz-quality` 均未执行。
- B2 `matching.py`/`common.py` 行数未达到目标；拆分前后等价性依赖现有全量测试与拓扑快照，尚未做独立复评。