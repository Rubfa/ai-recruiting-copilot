# A1（观测与按 purpose 的 LLM 预算）真实 `.env` 端到端验收 runbook

> 范围：仅 A1 候选（分支 `feature/perf-v2-a1`）的真实 `.env` 端到端验收步骤。
> 约束：**不读取/打印 `.env`、API Key 或真实简历原文/PII**；真实简历只留本机、不提交；隔离数据目录放 `data/_a1_real_<时间戳>/`（已 ignored，不得 `git add`）；真实 LLM 费用由执行者控制（建议 1 份简历 + 1 个 JD + 单次 HR 决策）。
> 自动化 Mock 测试不等于真实端到端验收：真实 `.env` 未执行前，A1 的"真实 usage/截断/超时/stage 证据"仍记为**未验收**。

## 0. 前置

1. **在主仓库目录启动，用 `--app-dir` 指向 A1 worktree**（当前环境 worktree 目录内新建 SQLite 可能 `unable to open database file`；数据目录统一放主仓库 `data/` 下）：
   - 确认 worktree 状态：`git -C "D:\PythonProject\AI_meeting_perf_v2_a1" status --short`（期望无未提交改动）与 `git -C "D:\PythonProject\AI_meeting_perf_v2_a1" log --oneline -1`。
2. 本机已配置真实 `.env`（`LLM_MODE=real`、真实 `LLM_API_KEY` 等；**不要打开/打印它**）。
3. 创建隔离数据目录（示例名，位于主仓库 `data/` 下，已 ignored）：

```powershell
Set-Location "D:\PythonProject\AI_ meeting"
New-Item -ItemType Directory -Force "D:\PythonProject\AI_ meeting\data\_a1_real_20261221" | Out-Null
```

4. 用环境变量把业务库/checkpoint/对象目录隔离到该目录（环境变量优先于 `.env` 中的同名项；不修改 `.env`）：

```powershell
$env:DATABASE_URL = "sqlite+aiosqlite:///D:/PythonProject/AI_ meeting/data/_a1_real_20261221/recruit.sqlite"
$env:CHECKPOINT_DB_PATH = "D:/PythonProject/AI_ meeting/data/_a1_real_20261221/checkpoints.sqlite"
$env:LOCAL_OBJECT_DIR = "D:/PythonProject/AI_ meeting/data/_a1_real_20261221/objects"
$env:MINIO_ENDPOINT = ""
```

> 若 `.env` 里配置了 `MINIO_*`，对象仍会写入 MinIO（隔离对象目录只对本地回退生效）；上面 `MINIO_ENDPOINT=` 置空走本地对象存储；不打印/修改 `.env` 文件本身。

## 1. 启动服务（网页真实端到端）

```powershell
Set-Location "D:\PythonProject\AI_ meeting"
& "D:\PythonProject\AI_ meeting\.venv\Scripts\python.exe" -m uvicorn app.main:app --app-dir "D:\PythonProject\AI_meeting_perf_v2_a1" --host 127.0.0.1 --port 8001 --timeout-graceful-shutdown 75
```

- 另开终端访问 `http://127.0.0.1:8001`（不要触碰/重启现有 8000 服务）。
- 通过界面依次：**岗位管理**（选一个 JD）→ **上传简历**（1 份真实简历：PDF/DOCX/MD/TXT 任一）→ **开始筛选** → 等待匹配报告 → HR 决策（建议先点「待定」；如需看题单可点「通过」）→ 题单锁定后进入**面试间**，提交 1–2 轮回答。

> 若只想先验证 A1 观测，不跑完整个面试：完成"筛选 → 匹配报告 → HR 决策（待定）"即可覆盖筛选链路；题单/面试建议至少各多走一步。

## 2. 运行中阶段可见（A1 新增）

筛选进行中（几十秒内），在另一个终端轮询：

```powershell
$app = "<申请编号，例如 app-xxxxxxxx>"
Invoke-RestMethod "http://127.0.0.1:8001/api/screenings/$app" | ConvertTo-Json -Depth 6
```

验收标准：
- 运行中 `GET /api/screenings/{app}` 返回 200（任务完成前不再 404），响应带 `data.stage`/`data.stage_state` 等运行中字段；`data.status` 以实际 run 行状态为准：已创建 run 行时为 `pending`（或该 run 的既有非终态），尚无 run 行时才为 `running`，**不要以 `status` 单字段判断运行中，以 `stage` 存在且 `stage_state=running` 为准**；
- `stage` 随进度变化，例如 `extract` / `resume_extract` / `match_score` / `blue_team` / `question_gen` 等（节点/Skill 开始时更新）；
- `GET /api/screenings/{app}/events` 的事件流中能看到 `type=stage` 事件；
- 任务结束进入 `awaiting_hr` 后，接口行为与旧版一致（不再暴露 `stage`，进行时态字段消失）。

## 3. 完成后核对用量与预算（只读，不打印简历原文）

筛选完成（进入 `awaiting_hr`）后，用 A1 的只读指标模块查看每个 skill 的耗时/tokens/截断情况：

```powershell
& "D:\PythonProject\AI_ meeting\.venv\Scripts\python.exe" -c "from app.services.metrics import load_skill_metrics; import json; m=load_skill_metrics('data/_a1_real_20261221/recruit.sqlite', application_id='<申请编号>'); print(json.dumps(m['by_skill'], ensure_ascii=False, indent=2))"
```

（更保险：把 `by_skill` 输出给验收人看即可；不要输出 `entries` 中的 quote/简历字段；该模块本身不读取简历原文。）

验收标准：
- `extract-profile`、`resume-extract`、`match-score`、`blue-team-review`（以及 HR 通过后的 `question-gen`、面试中的 `analyze-answer` / `plan-turn` / `compose-reply` / `evaluate-answer`）均出现在 `by_skill`；
- 真实模式下每项 `usage_known_calls` 与 `calls` 一致（provider 返回了 usage），`prompt_tokens`/`completion_tokens`/`tokens` 非 `null`/`0` 伪值；
- `truncated` 为 `0`（若 >0 说明某次响应 `finish_reason=length`；此时应记录错误码与对应 skill 名，不得视为通过）；
- `models` 为真实模型名（与 `.env` 的 `LLM_MODEL` 一致），不是 `mock-*`；
- 记录每项 `latency_ms` 与 `tokens` 作为 A2/A3 优化的真实基线（**只留元数据，不写简历内容**）。

额外（当前只读 SQL 也可核对，**只看元数据列**）：

```powershell
@'
import sqlite3, json
c = sqlite3.connect("data/_a1_real_20261221/recruit.sqlite")
rows = c.execute(
    "select node, json_extract(output_json,'$.skills') from step_runs where application_id=? order by created_at",
    ("<申请编号>",),
).fetchall()
print([(n, [(s.get("skill"), s.get("max_tokens"), s.get("finish_reason"), s.get("truncated"), s.get("model")) for s in json.loads(v or "[]")]) for n, v in rows])
'@ | & "D:\PythonProject\AI_ meeting\.venv\Scripts\python.exe" -
```

验收标准：
- **默认 `purposes: {}` 时每个 skill 的 `max_tokens` 应为 `null`（请求体不下发 `max_tokens`；manifest 的 `resume-extract` 8192、`match-score` 2048、`extract-profile` 2048、`question-gen` 4096、`repair-evidence` 1024、`analyze-answer` 2048、`plan-turn` 1024、`compose-reply` 2048、`evaluate-answer` 4096 仅用于上限校验/记录，不隐式下发）**；`ingest-parse` 为 `None` 表示非 LLM 技能；
- 仅当在 `llm.purposes.<purpose>.max_tokens` 显式配置了值时，对应 skill 的 `max_tokens` 才应为该值且不得超过 manifest 上限；
- `finish_reason` 为 `stop`；`truncated` 为 `false`；`model` 非空且为真实模型；
- 若 `purposes` 配置了覆盖（可选测试，例如临时把 `llm.purposes.resume_extract.model` 指向另一个可用模型/或 max_tokens 调小），应看到对应 skill 的 `model`/`max_tokens` 变为覆盖值；**该配置验证走 `config_sync` 且不影响 `.env` 与密钥**，验证完恢复配置并重新 `config_sync`。不强制本轮执行。

## 4. 按 purpose 配置 fail-closed 验证（可选，不花 LLM 费用）

在隔离的配置副本上验证（不修改仓库 `config/`）：

```powershell
Copy-Item config data\_a1_real_20261221\config_bad -Recurse -Force
# 用编辑器把 config_bad\settings.yaml 中 `purposes: {}` 改为 `purposes:\n    resume_extract:\n      max_tokens: 99999`
# （或用 PowerShell 的 -replace 完成），然后：
$env:LLM_MODE = "mock"   # 本步不调用真实 LLM
$env:REDIS_URL = ""
& "D:\PythonProject\AI_ meeting\.venv\Scripts\python.exe" scripts\config_sync.py --root data\_a1_real_20261221\config_bad --db data\_a1_real_20261221\bad.sqlite --json
# 期望：退出码 1，JSON ok=false，error 含 resume_extract 与 manifest；bad.sqlite 未被创建/写入
```

> 注意：`--root` 指向完整 `config` 副本（含 `config/*.yaml` 的 `CONFIG_FILES` 结构）；执行前先确认 `scripts/config_sync.py --help` 与现有 real-schema runbook 第 6 节口径。

## 5. 脱敏回填（验收记录）

完成后按现有格式新增 `docs/reviews/perf-v2-a1-real-e2e-001.md`（只写元数据/计数/sha256，**不写简历原文/quote/姓名/电话/邮箱/密钥**），至少包含：

- 执行时间（Asia/Shanghai）、分支 commit（`git rev-parse --short HEAD`）、`mode`/真实模型名；
- 每个 skill 的 `calls / ok / failed / usage_known_calls / tokens / prompt_tokens / completion_tokens / max_tokens / finish_reason / truncated / latency_ms`（来自 `load_skill_metrics` 的 `by_skill`）；
- 运行中 `GET /api/screenings/{app}` 的 `status` 与观察到的 `stage` 序列 / `events` 中 `stage` 事件数；
- 拟合/不符合项（例如截断、usage 缺失、超时）与错误码；
- 脱敏断言：不含 PII/简历原文/Key；`git status --short` 不出现 `data/_a1_real_*`；隔离库未入库。

判定门：
- **通过**：真实模式下全部 skill 有 usage、`truncated=0`、`finish_reason=stop`、默认 `max_tokens=null`（仅在显式 purpose 配置时非空且 ≤ manifest 上限）、运行时 `stage` 可见且完成后的接口与旧版一致、无静默回退 Mock；
- **不通过 / 变更请求**：出现任何静默 Mock 回退、usage 缺失且无说明、空输出/截断失败丢失 usage 或 `finish_reason`、默认下发 `max_tokens`、显式配置超过 manifest 上限、运行中接口 404/500；
- **未验收**：未执行真实 `.env` 端到端，仅自动化 Mock 契约/报告测试通过（实际 collect 数见当前 README `## 当前状态`）。
