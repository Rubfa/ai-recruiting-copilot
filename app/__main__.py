"""`python -m app` 入口：等价于 `python -m app.cli`。"""
from __future__ import annotations

from app.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
