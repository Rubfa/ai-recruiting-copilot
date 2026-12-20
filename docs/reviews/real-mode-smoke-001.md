# 真实 LLM 模式冒烟记录（real-mode-smoke-001）

- 日期：2026-12-20 上午
- 记录人：Lead-2
- 性质：**冒烟/连通性证据，不是正式验收**。正式独立复评由 evaluator 系列承担。
- 基线：HEAD `260ed2e`（M3 签收基线 `3ec46ef`，代码候选 `56201d2`）
- 环境：用户本机 `.env`（未读取/未打印密钥）：`LLM_MODE=real`、`LLM_BASE_URL=https://api.deepseek.com`、`LLM_MODEL=deepseek-flash`、API key 存在；`MILVUS_URI=http://localhost:19530`、`MILVUS_COLLECTION=recruit_knowledge_v1`；`MINIO_ENDPOINT=localhost:19000`、`MINIO_BUCKET=recruiting`；`REDIS_URL=redis://localhost:6379/0`。

## 1. 触发背景

用户质问“为什么配置了 real 还在用 Mock”（m02048 前后）。Lead-2 核对发现：

- 测试默认隔离 `.env`，统一走 Mock（这是离线可复现门禁，不是真实链路证据）。
- **API 路径**（`app/api/app.py` 的 `create_app` → `ScreeningEngine` / `InterviewService`）在 `LLM_MODE=real` 时会构造真实 Provider（`app/engine/service.py` 的 `create_provider(settings.llm_mode, ...)`、`app/engine/interview_service.py` 的 `create_provider_from_settings(...)`）。
- **CLI 路径**（`app/cli.py` 的 `screen` / `interview` / `demo`）硬编码 `MockProvider()`，忽略 `LLM_MODE`，导致 `python -m app.cli screen --json` 输出 `mode: "mock"`。已在 `task-14` 要求修复（CLI 跟随 `LLM_MODE=real` 或显式 `--real` 开关，且不得静默降级）。

## 2. 真实 API 冒烟过程与结果

冒烟脚本临时放在 `data/_real_api_smoke/run_smoke.py`（已清理）：使用 `TestClient(create_app(settings, business_db_path=..., checkpoint_db_path=...))`，**不注入任何 provider**，由真实 `.env` 配置构造 Provider；数据目录为临时 SQLite。

| 步骤 | 接口/动作 | 结果 |
| --- | --- | --- |
| 健康检查 | `GET /api/health` | 200；`mode=real`、`llm_mode=real` |
| 建岗位 | `POST /api/jobs` | 201 |
| 上传简历 | `POST /api/resumes` | 201 |
| 筛选 | `POST /api/screenings` | 201；耗时约 21.0 s；`status=awaiting_hr`；`interrupted=true`；`total_score=39.4`；`score_status=scored`；`flags=[optional_dim_zeroed:d09]`；`model=deepseek-flash`；`mode=real` |
| 报告 | `GET /api/screenings/{id}/report` | 200；`dims=11`；`total=39.4` |
| HR 决策（通过） | `POST /api/decisions` | 200；耗时约 48.8 s；`status=completed`；`question_count=10`；`question_set_id=qs:app-real-001:v1` |
| 创建面试 | `POST /api/interviews` | 201；`id=iv-81f4dc7a75`；`status=in_progress` |
| 回答第 1 题 | `POST /api/interviews/{id}/answers` | 200；耗时约 7.1 s；`turn_no=1`；`action=probe_evidence` |
| 提前结束 | `POST /api/interviews/{id}/end` | 200；`status=awaiting_hr` |
| 面试终评报告 | `GET /api/interviews/{id}/report` | 200；`recommendation=不推荐`；`report_present=true` |
| 面试 HR 终局 | `POST /api/interviews/{id}/hr-decision` | 200 |
| 总耗时 | — | 80.7 s |

观察：
- 真实 LLM 节点确实调用 DeepSeek（`mode=real`、`model=deepseek-flash`）；未联网/失败时由既有 `openai_compatible` 错误路径显式报错，不静默回退 Mock（有既有测试覆盖）。
- `step_runs` 本次共 30 行：`mode=real` 12 行、覆盖 9 个不同 `prompt_hash`；`mode=mock` 18 行为未调用 LLM 的确定性节点；`plan_turn` 同时出现 mock 与 real 两种记录（口径待 `task-14` 统一）。
- 说明：本次冒烟只验证了“真实 API + 真实 DeepSeek”路径能走通两场景后端主链；**不代表**真实 LLM 输出质量、rerun/蓝军/修复重试全部分支、SSE 真实网络、进程级 kill-resume、Milvus/MinIO/Redis 真实业务链路或浏览器 UI；这些仍记 `未验收`。

## 3. 清理与边界

- 清理：`data/_real_mode_smoke`、`data/_real_api_smoke` 及当轮 13 个临时/草稿项；工作树当时 clean，HEAD `260ed2e`；未改动 `m3-candidate-2` / `m3-accepted` 标签；未 push。
- 本记录只归档冒烟事实，不构成签收或验收；正式验收以独立复评报告与 Lead 签收文档为准。
