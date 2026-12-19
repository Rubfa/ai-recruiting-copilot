"""环境变量设置（仅从 .env / 进程环境读取；密钥不写日志、不进缓存）。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.domain.enums import LLMMode

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """极简 .env 加载：只补充未设置的键，不覆盖进程环境变量。"""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    llm_mode: LLMMode
    database_url: str
    checkpoint_db_path: str
    sqlite_busy_timeout_ms: int
    local_object_dir: str
    redis_url: str | None
    config_dir: Path

    @property
    def business_db_path(self) -> Path:
        # 从 sqlite+aiosqlite:///data/recruit.sqlite 解析出本地文件路径 data/recruit.sqlite
        url = self.database_url
        if ":///" in url:
            return Path(url.split(":///", 1)[1])
        return Path("data/recruit.sqlite")


def load_settings(env_file: str | Path | None = None) -> Settings:
    _load_dotenv(Path(env_file) if env_file is not None else REPO_ROOT / ".env")
    mode_raw = (os.environ.get("LLM_MODE") or "mock").strip().lower()
    try:
        mode = LLMMode(mode_raw)
    except ValueError as exc:
        raise ValueError(f"LLM_MODE 非法: {mode_raw!r}（只允许 mock / real）") from exc
    return Settings(
        llm_mode=mode,
        database_url=os.environ.get(
            "DATABASE_URL", "sqlite+aiosqlite:///data/recruit.sqlite"
        ),
        checkpoint_db_path=os.environ.get("CHECKPOINT_DB_PATH", "data/checkpoints.sqlite"),
        sqlite_busy_timeout_ms=int(os.environ.get("SQLITE_BUSY_TIMEOUT_MS", "5000")),
        local_object_dir=os.environ.get("LOCAL_OBJECT_DIR", "data/objects"),
        redis_url=os.environ.get("REDIS_URL") or None,
        config_dir=Path(os.environ.get("CONFIG_DIR", str(REPO_ROOT / "config"))),
    )
