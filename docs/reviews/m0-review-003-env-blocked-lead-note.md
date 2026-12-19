# m0-review-003 环境阻塞结论的 Lead 更正记录（2026-12-20 00:58）

> 结论：`m0-review-003-env-blocked.md` 中“uv CPython 3.12.11 的 SQLite 文件库写入整体失效”的判断不成立；同一 `.venv\Scripts\python.exe` 在仓库内 `data/` 目录可正常建库、重开、落盘。M0-A 签收依据不变，M1 验收按 `m1-acceptance-eval-plan-001.md` 的 G-1 门现场复测即可。

## 1. 复测结果（G-1 同口径）

执行解释器：`.venv\Scripts\python.exe`（uv CPython 3.12.11 / SQLite 3.50.4 / 机器 `huaiwu`）。

在 `data/_g1/g1_check.sqlite` 使用 `app.core.db.BUSINESS_SCHEMA` 建表并关闭连接，再重新打开统计表：

```text
python= 3.12.11 sqlite= 3.50.4 machine= huaiwu
tables= 18 size= 212992 reopen_ok= True
candidates,config_items,config_snapshots,decision_feedback,documents,evidence_spans,hr_decisions,interview_messages,interview_reports,interviews,jobs,match_reports,outbox,question_sets,question_stats,questions,screening_runs,step_runs
```

## 2. 报告结论偏差的原因

- evaluator 当时的复现中，`/tmp`（`C:\Users\23326\AppData\Local\Temp`）与部分仓库外目录对 venv 进程不可写，`tempfile.gettempdir()` 回退到当前目录；当命令工作目录位于受 DSH 工具沙箱限制的路径时，SQLite 文件库表现为“建表后文件 0 字节 / 表不存在”，与运行时代码无关。
- 作为对照：同一 `.venv\Scripts\python.exe` 在仓库内 `data/` 下建库 18 表、文件 212,992 字节、重开可读；M0 的 `python -m app.cli demo --use-golden-sample` 在仓库内 `--data-dir` 下退出码 0（`recruit.sqlite` 237,568 字节、`checkpoints.sqlite` 495,616 字节）。
- 因此 `m0-review-003-env-blocked.md` 保留为审计记录，但其“环境阻塞、SQLite 运行时损坏”的结论由本记录更正；后续环境门以 `m1-acceptance-eval-plan-001.md` 的 G-1 现场独立复测为准。
