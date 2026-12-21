"""环境变量设置（仅从 .env / 进程环境读取；密钥不写日志、不进缓存）。

新增 LLM_* / MINIO_* 字段均有默认值，保持 M0 测试里 `Settings(...)` 的既有构造方式兼容。
密钥字段（llm_api_key / minio_secret_key）只保存在 Settings，不进入日志、配置快照或 config_items。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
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


def _env_float(name: str) -> float | None:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} 非法: {raw!r}（需要数字）") from exc


def _env_int(name: str) -> int | None:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} 非法: {raw!r}（需要整数）") from exc


@dataclass(frozen=True)
class Settings:
    llm_mode: LLMMode
    database_url: str
    checkpoint_db_path: str
    sqlite_busy_timeout_ms: int
    local_object_dir: str
    redis_url: str | None
    config_dir: Path
    # ---- M1 新增（均带默认值，保持旧构造兼容；密钥字段 repr=False）----
    llm_base_url: str | None = None
    llm_api_key: str = field(default="", repr=False)
    llm_model: str | None = None
    llm_timeout_seconds: float | None = None
    llm_max_retries: int | None = None
    llm_json_repair_max: int | None = None
    minio_endpoint: str | None = None
    minio_access_key: str | None = None
    minio_secret_key: str | None = field(default=None, repr=False)
    minio_bucket: str = "recruit"
    minio_secure: bool = False
    # ---- M1 切片 C：RAG Spike（Milvus REST）与面试鸭可选参考源（默认关闭）----
    milvus_uri: str | None = None
    milvus_collection: str = "recruit_knowledge_v1"
    mianshiya_enabled: bool = False
    mianshiya_base_url: str = "https://www.mianshiya.com"
    mianshiya_timeout_seconds: float = 2.0
    mianshiya_max_results: int = 5
    # ---- task-13：真实 BGE-M3 / BGE-Reranker-Large 本地模型目录（留空则显式降级哈希检索）----
    # 仅保存本机路径，不进入日志、配置快照或 config_items；设备默认 cpu
    bge_m3_model_path: str | None = None
    bge_reranker_path: str | None = None
    embedding_device: str = "cpu"
    # ---- A2 异步筛选任务队列（单进程 worker；inline 仅供测试同步语义）----
    screening_jobs_mode: str = "worker"
    screening_worker_count: int = 2
    screening_job_heartbeat_seconds: float = 10.0
    screening_job_lease_seconds: float = 30.0
    screening_graceful_shutdown_seconds: float = 75.0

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
        llm_base_url=os.environ.get("LLM_BASE_URL") or None,
        llm_api_key=os.environ.get("LLM_API_KEY") or "",
        llm_model=os.environ.get("LLM_MODEL") or None,
        llm_timeout_seconds=_env_float("LLM_TIMEOUT_SECONDS"),
        llm_max_retries=_env_int("LLM_MAX_RETRIES"),
        llm_json_repair_max=_env_int("LLM_JSON_REPAIR_MAX"),
        minio_endpoint=os.environ.get("MINIO_ENDPOINT") or None,
        minio_access_key=os.environ.get("MINIO_ACCESS_KEY") or None,
        minio_secret_key=os.environ.get("MINIO_SECRET_KEY") or None,
        minio_bucket=os.environ.get("MINIO_BUCKET") or "recruit",
        minio_secure=(os.environ.get("MINIO_SECURE") or "").strip().lower() in ("1", "true", "yes"),
        milvus_uri=os.environ.get("MILVUS_URI") or None,
        milvus_collection=os.environ.get("MILVUS_COLLECTION") or "recruit_knowledge_v1",
        mianshiya_enabled=(os.environ.get("MIANSHIYA_ENABLED") or "false").strip().lower()
        in ("1", "true", "yes"),
        mianshiya_base_url=os.environ.get("MIANSHIYA_BASE_URL") or "https://www.mianshiya.com",
        mianshiya_timeout_seconds=_env_float("MIANSHIYA_TIMEOUT_SECONDS") or 2.0,
        mianshiya_max_results=_env_int("MIANSHIYA_MAX_RESULTS") or 5,
        bge_m3_model_path=(os.environ.get("BGE_M3_MODEL_PATH") or "").strip() or None,
        bge_reranker_path=(os.environ.get("BGE_RERANKER_PATH") or "").strip() or None,
        embedding_device=(os.environ.get("EMBEDDING_DEVICE") or "cpu").strip().lower() or "cpu",
        screening_jobs_mode=(os.environ.get("SCREENING_JOBS_MODE") or "worker").strip().lower() or "worker",
        screening_worker_count=(
            max(1, min(8, w)) if (w := _env_int("SCREENING_WORKERS")) is not None else 2
        ),
        screening_job_heartbeat_seconds=_env_float("SCREENING_JOB_HEARTBEAT_SECONDS") or 10.0,
        screening_job_lease_seconds=_env_float("SCREENING_JOB_LEASE_SECONDS") or 30.0,
        screening_graceful_shutdown_seconds=_env_float("SCREENING_GRACEFUL_SHUTDOWN_SECONDS") or 75.0,
    )
