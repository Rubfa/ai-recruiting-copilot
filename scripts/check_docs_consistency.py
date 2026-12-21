#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文档口径对账脚本（R-07）。

用途：所有方案/架构文档改完后跑一次，防「同步 6 份文档靠人肉必漂移」。
检查三类：
  A. 禁止残留：已废弃口径不得再出现（历史说明行除外）。
  B. 必须事实：R-01..R-07 冻结口径必须在对应文档出现。
  C. 本地链接：README 的 Markdown 相对链接指向的本地文件必须存在。

用法：python scripts/check_docs_consistency.py
退出码：0 = 全部通过；1 = 有漂移（逐条打印 文件:行号）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

DOCS = [
    "README.md",
    "docs/adr-001-langgraph.md",
    "docs/MODULE_DESIGN.md",
    "docs/PROJECT_PLAN.md",
    "docs/langgraph-architecture.html",
    "docs/config-cache-architecture.html",
]

# A. 禁止残留（pattern, 允许出现的行内白名单关键词）
FORBIDDEN = [
    ("初评与复评", ()),
    ("update_memory", ()),
    ("追问强度", ()),
    ("本科以下", ()),
    ("L2 · Redis（可选）", ()),
    ("可选降级", ()),
    ("可选 profile", ()),
    ("12 个固定顺序节点", ()),
    ("本科硬门槛", ()),
    ("L2 Redis（可选", ()),
    ("L2 Redis（仅配置，可选", ()),
    ("Redis 仅作为配置读取的 L2 缓存（可选", ()),
    ("旧项目复用前提（待路径）", ()),
    ("manifest." + "yaml", ()),  # 旧扩展名已全量迁 JSON，任何出现都视为回退
    ("85.06%", ()),  # 错误覆盖率口径（行+分支综合 Cover 误写为行覆盖率）
    ("79.43%", ()),  # 不可复现的错误分支覆盖率
    ("S4 待启动", ()),  # S4 自动化签收通过后，README/计划不得再回退为待启动
]

# A2. 条件允许：只有“旧称/已废弃/此前”这类历史说明行可提旧名
CONDITIONAL = [
    ("workflow_runs", ("旧称", "已废弃")),
    ("工作流", ("此前", "不再", "旧称")),
    ("⑬", ()),  # 场景二节点已重编为 ⑩⑪⑫，不应再有 ⑬
]

# B. 必须事实：每条 (文件, 必须包含的文本)
REQUIRED = {
    "README.md": [
        "12 个主节点 + 4 个辅助/分支节点",
        "12 主节点 + 4 辅助/分支",
        "screen:{application_id}:v{run_version}",
        "JD.min_degree",
        "rerun_from",
        "awaiting_hr",
        "needs_manual_education",
        "held-out",
        "接口对账清单",
        "NullCache",
        "初评与蓝军复核均分差",
        "AsyncSqliteSaver",
        "parsed_text",
        "llm_redacted_text",
        "should_end 是 evaluate_answer 的条件边",
        "输入感知",
        "只替代 LLM",
        "负例",
        "outbox",
        "aiosqlite",
        "manifest.json",
        "行 88.37%",
        "分支 73.93%",
    ],
    "docs/adr-001-langgraph.md": [
        "screen:{application_id}:v{run_version}",
        "JD.min_degree",
        "rerun_from",
        "awaiting_hr",
        "needs_manual_education",
        "初评与蓝军复核均分差",
        "AsyncSqliteSaver",
        "12 节点 = 11 主节点 + `fallback_plan`",
        "只替代 LLM",
        "负例",
        "outbox",
        "aiosqlite",
        "接口对账固定格式",
    ],
    "docs/MODULE_DESIGN.md": [
        "JD.min_degree",
        "rerun_from",
        "awaiting_hr",
        "needs_manual_education",
        "llm_redacted_text",
        "parsed_text",
        "AsyncSqliteSaver",
        "乐观锁",
        "held-out",
        "接口对账清单",
        "输入感知",
        "只替代 LLM",
        "负例",
        "outbox",
        "aiosqlite",
    ],
    "docs/PROJECT_PLAN.md": [
        "JD.min_degree",
        "screen:{application_id}:v{run_version}",
        "rerun_from",
        "awaiting_hr",
        "needs_manual_education",
        "held-out",
        "step_runs",
        "check_docs_consistency.py",
        "接口对账清单",
        "parent_run_id",
        "输入感知",
        "只替代 LLM",
        "负例",
        "outbox",
        "aiosqlite",
    ],
    "docs/langgraph-architecture.html": [
        "screen:{application_id}:v{run_version}",
        "degree_rank",
        "JD.min_degree",
        "needs_manual_education",
        "awaiting_hr",
        "rerun_from",
        "12 个主节点 + 4 个辅助/分支节点",
        "should_end?（条件边）",
        "共 12 节点 = 11 主 + fallback_plan",
        "Mock 边界与负例",
        "R-09",
        "R-10",
    ],
    "docs/config-cache-architecture.html": [
        "NullCache",
        "默认路线",
        "30 天",
    ],
}


def main() -> int:
    problems: list[str] = []
    for rel in DOCS:
        path = ROOT / rel
        if not path.exists():
            problems.append(f"{rel}: 文件不存在")
            continue
        lines = path.read_text(encoding="utf-8").splitlines()

        # A / A2：禁止残留口径与条件允许检查
        for i, line in enumerate(lines, 1):
            if re.search(r"(?<!Async)SqliteSaver", line) and not any(k in line for k in ("禁止", "无同步", "不得", "不可", "混用", "不要")):
                problems.append(f"{rel}:{i}: 现行描述疑似同步 SqliteSaver（应为 AsyncSqliteSaver）→ {line.strip()[:120]}")
            for pat, allowed in FORBIDDEN:
                if pat in line:
                    problems.append(f"{rel}:{i}: 禁止残留 `{pat}` → {line.strip()[:120]}")
            for pat, allowed in CONDITIONAL:
                if pat in line and not any(k in line for k in allowed):
                    problems.append(f"{rel}:{i}: 旧口径 `{pat}` 未标历史（允许词 {allowed}）→ {line.strip()[:120]}")

        # B：必须事实检查
        text = "\n".join(lines)
        for need in REQUIRED.get(rel, []):
            if need not in text:
                problems.append(f"{rel}: 缺少冻结口径 `{need}`")

    # C. README 本地 Markdown 链接存在性
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    # C2. README 状态、TOC 与章节标题必须一致（防“状态表已更新、TOC/标题仍写待启动”漏网）
    if "S4 自动化签收通过" in readme:
        for i, line in enumerate(readme.splitlines(), 1):
            if line.lstrip().startswith(("- [简历筛选整体流程", "## 简历筛选整体流程")) and "S4 自动化签收通过" not in line:
                problems.append(f"README.md:{i}: S4 TOC/标题状态未同步 → {line.strip()[:120]}")
    for m in re.finditer(r"\]\(([^)]+)\)", readme):
        target = m.group(1).strip()
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        file_part = target.split("#", 1)[0]
        if not file_part:
            continue
        if not (ROOT / file_part).exists():
            problems.append(f"README.md: 本地链接目标不存在 `{target}`")

    if problems:
        print(f"FAIL: {len(problems)} 处文档口径漂移")
        for p in problems:
            print(" -", p)
        return 1
    print("PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
