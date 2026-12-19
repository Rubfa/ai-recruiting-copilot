"""应用入口：FastAPI 的 ``app``（uvicorn app.main:app）与 CLI 转发（python -m app.main --help）。

M1 起此模块导出 FastAPI 应用；仅构造应用对象，不在 import 时打开数据库（生命周期在 lifespan 中管理）。
``python -m app.main`` 仍等价于 ``python -m app.cli``，保持 M0 兼容。
"""
from __future__ import annotations

from app.api import create_app
from app.cli import main

app = create_app()

__all__ = ["app", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
