"""最小入口兼容模块：`python -m app.main --help` 等价于 `python -m app.cli`（P0-G0-3）。

M1 起此处将承载 FastAPI app（uvicorn app.main:app）；M0 只提供 CLI 转发，不启动服务。
"""
from __future__ import annotations

from app.cli import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
