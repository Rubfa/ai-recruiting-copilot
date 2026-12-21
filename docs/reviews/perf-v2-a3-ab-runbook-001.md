# resume_extract A/B 运行说明（用户本地执行）

- 分支：`feature/perf-v2-post-a2`
- 脚本：`scripts/run_resume_extract_ab.py`
- 主模型：`deepseek-flash`（来自本地 `.env` 的真实 Provider 配置）
- 候选模型：`qwen3.7-flash`（DashScope OpenAI 兼容接口；Key 仅从 `QIANWEN_API_KEY` 或 `DASHSCOPE_API_KEY` 读取）
- A/B 只调用 `resume-extract` Skill；不改业务默认模型，不默认下发 `max_tokens`。

## 前置配置

1. 确认 `.env` 中真实主模型可用（`LLM_MODE=real`）；本脚本不会打印或修改 `.env`。
2. 在当前终端确认千问 Key 已加载（不要打印 Key 内容）：

```powershell
# 新开终端通常会自动继承用户环境变量；若当前终端没有，可在本次会话加载：
$env:QIANWEN_API_KEY = [Environment]::GetEnvironmentVariable("QIANWEN_API_KEY", "User")
if (-not $env:QIANWEN_API_KEY) { Write-Output "QIANWEN_API_KEY 未配置" }
```

如提示未配置，在本地执行（不要把真实 Key 发到对话或提交到 Git）：

```powershell
[Environment]::SetEnvironmentVariable("QIANWEN_API_KEY", "<新Key>", "User")
```

## 执行 A/B

```powershell
cd "D:\PythonProject\AI_meeting_perf_v2_post_a2"

& "C:\Users\23326\AppData\Local\Temp\post_venv312\Scripts\python.exe" -B scripts\run_resume_extract_ab.py `
  --resume "<你的本地真实简历路径>" `
  --runs 3 `
  --candidate-model qwen3.7-flash `
  --budget-tokens 300000 `
  --budget-cny 10 `
  --main-input-per-m "<主模型输入单价，可选>" `
  --main-output-per-m "<主模型输出单价，可选>" `
  --i-understand-real-llm-cost
```

- 不传 `--i-understand-real-llm-cost` 时脚本直接退出（退出码 2），不会发起真实调用。
- 默认每臂跑 3 次（共 6 次 `resume_extract`），两臂交错执行；任一臂失败会记录 `error_code`，不替换主模型。
- 累计 token ≥ `--budget-tokens` 或估算成本 ≥ `--budget-cny` 时立即停止，不再调用；主动停止的记录会标记 `AB_BUDGET_EXCEEDED`。
- 主模型单价未配置时只能按 token 上限硬停；为了准确执行“10 元先到先停”，请按 `.env` 网关实际单价传入 `--main-input-per-m` / `--main-output-per-m`。
- 候选默认单价：输入 0.2 元/百万、输出 0.8 元/百万（`qwen3.7-flash` ≤32K 档）；若单次输入超过 32K，请按官网阶梯价调整参数。

## 输出与验收

- 输出目录：默认 `data/_ab_resume_extract/`（gitignored）。
  - `ab_summary.json`：机器可读统计（tokens、成本估算、每臂每轮结果、是否触发预算）
  - `ab_report.md`：脱敏报告（不含简历原文、quote、文件名、PII）
- 查看报告：

```powershell
Get-Content data\_ab_resume_extract\ab_report.md
```

- 判定口径：
  - 两臂各 3 次均 `ok`，schema/quote 回验通过，候选延迟与估算成本可接受 → 候选可用于 `resume_extract`；
  - 候选任意质量门失败或超预算 → 记录失败并保留主模型 `deepseek-flash`；
  - 只有 1 份真实简历时，同一样本重复 3 次只能作为该样本 A/B 证据；“3 份不同简历”门槛仍标未验收。
- 脚本与预算守卫单测：`tests/test_a3_resume_extract_ab.py`（4 passed，不发真实请求）。
- 本次未在开发环境执行真实 A/B（由用户在本地运行），未发生 A/B 费用。