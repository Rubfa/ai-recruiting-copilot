# 性能 v2 阶段 1 真实 SLO 采样报告（W3-pre 基线）

- 日期：2026-12-21（UTC+8 17:04–17:19）
- 分支：`feature/perf-v2-post-a2`（采样时服务代码 HEAD=`0134df5`，未包含 W4 A3 改动）
- 结论：**未验收（样本门槛未满足；可作为真实基线参考）**
  - 原因：不同真实简历 1 份 < 3 份；缺少 `decision_pass` / `decision_reject` 接单样本。
  - 已完成部分：10/10 次真实筛选全部 `awaiting_hr`，0 失败，接单 P95 达标，端到端 P50 未超过 80s 上限。
- 数据来源：`scripts/perf_slo_report.py` 对本地 gitignored 数据目录 `data/_w3_pre_20261221/` 的只读汇总（`baseline_summary.json` / `baseline_report.md`）；真实简历正文、文件名与路径不进入本报告。

## 运行边界（真实服务，非 Mock）

- 使用用户 `.env` 中的真实 LLM 与真实依赖配置（不打印、不落盘任何 Key）；`DATABASE_URL`、`CHECKPOINT_DB_PATH`、`LOCAL_OBJECT_DIR` 指向隔离数据目录；`MINIO_ENDPOINT=""` 时对象存储显式回退本地目录；`SCREENING_JOBS_MODE=worker`（2 worker）。
- 服务端口 8004，采样脚本通过 HTTP 调用 `/api/screenings` 并轮询到 `awaiting_hr`/终态；采样结束后服务已停止。
- 10 个 application（`app-w3pre-01..10`）分别使用同一份本地真实 PDF，resume_key 去重为 1 个（`afc14af65b44`，报告仅展示前 12 位 `afc14af65b`）。

## 样本概览

| 指标 | 值 |
| --- | --- |
| screen 尝试数 | 10 |
| 不同简历（resume_key 去重） | 1 |
| 失败/超时数 | 0 |
| 失败率 | 0.00% |
| 硬门槛拒绝（不入 e2e 分位） | 0 |
| 各结果计数 | `{"awaiting_hr": 10}` |

## 接单延迟（HTTP 202）

| 动作 | n | P50(ms) | P95(ms) | min | max |
| --- | --- | --- | --- | --- | --- |
| screen | 10 | 8.9 | 30.1 | 7.7 | 30.1 |
| decision_pass | 0 | — | — | — | — |
| decision_reject | 0 | — | — | — | — |

- 判据：接单 P95 ≤ 1000ms。`screen` 达标（30.1ms）；`decision_pass/reject` 无样本，**未验收**。

## 端到端（job 入队到 `awaiting_hr` 投影就绪，秒）

| n | P50 | P95 | min | max |
| --- | --- | --- | --- | --- |
| 10 | 77.52 | 91.84 | 63.24 | 91.84 |

- 判据：端到端 P50 ≤ 基线 P50（上限 80s）；本角色为 baseline，P50=77.52s ≤ 80s，仅表示基线记录；**W3-post（A3 优化后）尚未采样，阶段 1 最终 SLO 未验收**。

## Token 与成本

| 项目 | 值 |
| --- | --- |
| tokens 合计（DB 只读补齐，10 样本） | 588,259 |
| prompt tokens | 332,467 |
| completion tokens | 255,792 |
| 成本估算 | 未提供单价，未计算 |

- 说明：逐样本表 `tokens` 显示 0 是因为采样 HTTP JSON 未携带 token 字段；汇总的 tokens 来自 DB 只读查询，两者口径差异已记录；原始证据不伪造。

## 逐样本明细（脱敏）

| sample | 动作 | 简历key | HTTP | 接单ms | e2e_s | 结果 | 失败 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| s01 | screen | afc14af65b | 202 | 30.1 | 70.82 | awaiting_hr | 否 |
| s02 | screen | afc14af65b | 202 | 8.0 | 91.84 | awaiting_hr | 否 |
| s03 | screen | afc14af65b | 202 | 8.9 | 82.78 | awaiting_hr | 否 |
| s04 | screen | afc14af65b | 202 | 11.2 | 90.34 | awaiting_hr | 否 |
| s05 | screen | afc14af65b | 202 | 10.1 | 73.77 | awaiting_hr | 否 |
| s06 | screen | afc14af65b | 202 | 8.5 | 75.28 | awaiting_hr | 否 |
| s07 | screen | afc14af65b | 202 | 7.7 | 63.24 | awaiting_hr | 否 |
| s08 | screen | afc14af65b | 202 | 9.3 | 72.31 | awaiting_hr | 否 |
| s09 | screen | afc14af65b | 202 | 8.9 | 79.77 | awaiting_hr | 否 |
| s10 | screen | afc14af65b | 202 | 7.8 | 84.29 | awaiting_hr | 否 |

DB 计数：`screening_jobs=10`、`screening_runs=10`、`step_runs=97`、`match_reports=0`。

## 面试样本（另列）

- 场次 0，轮次 0；回答→下一句 P50/P95 无样本；**未验收**（门槛 ≥3 场 / ≥10 轮）。

## 降级边界与未验收清单

- 环境降级：MinIO 未配置时使用本地对象目录回退；知识库未配置 Milvus/BGE 时使用仓库既有的显式降级适配器（与真实依赖能力非等价）。
- 未执行/未验收：
  - `decision_pass` / `decision_reject` 接单 P95；
  - 多个不同真实简历（≥3 份）样本；
  - W3-post（A3a/A3b/A3c 优化后）真实复采与 P50/P95 对比；
  - 面试 ≥3 场 / ≥10 轮与延迟 SLO；
  - 真实 `.env` 下失败任务重试、LLM 调用进行中取消、多 worker 并发等场景（沿用既有证据文档口径，保持未验收）。
- 本报告所有结论仅针对上述 10 次真实筛选基线；不将基线数据包装为阶段 1 验收通过。