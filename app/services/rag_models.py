"""真实 RAG 模型适配层：BGE-M3（稠密 1024 + 稀疏 lexical_weights）与 BGE-Reranker-Large（0–1 重排分）。

口径（task-13 / docs/reviews/rag-embedding-audit-001.md）：
- 真实路径：BGE-M3 输出 1024 维 L2 归一化稠密向量与稀疏 lexical_weights；
  BGE-Reranker-Large 以 sigmoid 归一化输出 0–1 重排分；
- 只从本机模型目录加载（不下载、不联网）；模型实例按 (路径, 设备) 进程内缓存，避免重复加载；
- 路径为空/不存在/缺少权重文件/设备不可用/加载失败一律抛 ``RagModelError``（带可读原因），
  由 ``knowledge.py`` 显式降级到确定性哈希 64 维路径并暴露 ``degraded=True`` 与原因，
  绝不静默冒充 BGE-M3；
- 异常信息经 ``redact_text`` 截断，不记录密钥；模型路径只在错误原因中出现，不写入配置快照/缓存。
"""
from __future__ import annotations

import hashlib
import logging
import math
import threading
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence, runtime_checkable

from app.core.redaction import redact_text

logger = logging.getLogger(__name__)

# 真实模型后端标识（与降级哈希后端严格区分，不得混用）
BGE_M3_BACKEND = "bge-m3"
BGE_RERANKER_BACKEND = "bge-reranker-large"
HASH_BACKEND = "hash"
BGE_M3_DIM = 1024
HASH_FALLBACK_DIM = 64

# 模型权重文件名白名单：按优先级查找；reranker 不能用 618KB 的 onnx/model.onnx
_M3_WEIGHT_FILES = ("pytorch_model.bin", "model.safetensors")
_RERANKER_WEIGHT_FILES = ("model.safetensors", "pytorch_model.bin")
# D-RAG-01：模型目录必需伴随文件（缺一即抛 RagModelError）。
# BGE-M3 的 sparse_linear.pt / colbert_linear.pt 若缺失，FlagEmbedding 会静默“新初始化”而非报错，
# 导致稀疏路全零/随机且不报错；因此必须在加载前 fail closed，并在错误里列出缺失文件名。
# tokenizer 校验按实际加载所需取 tokenizer.json + sentencepiece.bpe.model（ModelScope 完整 BGE-M3
# 快照不含 tokenizer_config.json，但包含这两个文件；不得把 HF 缺失 .pt 的快照当推荐目录）。
_M3_REQUIRED_FILES = (
    "sparse_linear.pt",
    "colbert_linear.pt",
    "config.json",
    "tokenizer.json",
    "sentencepiece.bpe.model",
)
_RERANKER_REQUIRED_FILES = (
    "config.json",
    "tokenizer.json",
    "sentencepiece.bpe.model",
)

# 进程内模型缓存（键：BGE-M3 目录、reranker 目录、设备），只缓存加载成功的实例
_PROVIDER_CACHE: dict[tuple[str, str, str], tuple[Any, Any]] = {}
_CACHE_LOCK = threading.Lock()


class RagModelError(RuntimeError):
    """真实 RAG 模型路径非法、设备不可用或加载失败（上层必须显式降级并暴露原因）。"""


@runtime_checkable
class EmbeddingProvider(Protocol):
    """嵌入提供方协议：稠密向量 + 稀疏词法权重（真实 BGE-M3 或测试替身）。"""

    backend: str
    dim: int

    def embed_documents(self, texts: Sequence[str]) -> tuple[list[list[float]], list[dict[str, float]]]:
        """批量编码文档，返回等长的稠密向量列表与稀疏权重列表。"""
        ...

    def embed_query(self, text: str) -> tuple[list[float], dict[str, float]]:
        """编码查询，返回单个稠密向量与稀疏权重。"""
        ...


@runtime_checkable
class RerankProvider(Protocol):
    """重排提供方协议：给定查询与候选文本，返回 0–1 分（越大越相关）。"""

    backend: str

    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        """批量打分，返回与 texts 等长的 0–1 浮点分列表。"""
        ...


# --------------------------------------------------------------------------- #
# 路径/设备/权重文件校验（失败信息必须可读，不静默）
# --------------------------------------------------------------------------- #
def _validate_model_dir(path: str | Path, label: str) -> Path:
    """校验模型目录存在且为目录；否则抛 RagModelError。"""
    raw = str(path or "").strip()
    if not raw:
        raise RagModelError(f"{label} 模型路径为空")
    directory = Path(raw)
    if not directory.exists():
        raise RagModelError(f"{label} 模型路径不存在: {directory}")
    if not directory.is_dir():
        raise RagModelError(f"{label} 模型路径不是目录: {directory}")
    return directory


def _find_weights_file(directory: Path, label: str, candidates: Sequence[str]) -> Path:
    """在模型目录中按优先级查找权重文件；找不到可用权重文件时抛 RagModelError。"""
    for name in candidates:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    raise RagModelError(
        f"{label} 模型目录缺少可用权重文件（需要 {' / '.join(candidates)} 之一）: {directory}"
    )


def _find_missing_required_files(directory: Path, required: Sequence[str]) -> list[str]:
    """返回模型目录中缺失的必需文件名列表（顺序与 required 一致）。"""
    return [name for name in required if not (directory / name).is_file()]


def _validate_required_files(directory: Path, label: str, required: Sequence[str], kind: str) -> None:
    """D-RAG-01：校验模型目录必需伴随文件；缺失时抛 RagModelError 并列出全部缺失文件名。"""
    missing = _find_missing_required_files(directory, required)
    if missing:
        hint = (
            "请使用包含 sparse_linear.pt 与 colbert_linear.pt 的完整 BGE-M3 目录"
            "（如 ModelScope 快照），HF 快照缺这两个文件不得用于真实路径"
            if kind == "bge-m3"
            else "请使用包含 config.json 与 tokenizer 文件的完整 reranker 目录"
        )
        raise RagModelError(
            f"{label} 模型目录缺少必需文件: {', '.join(missing)}（{hint}）: {directory}"
        )


def _file_fact(directory: Path, name: str) -> tuple[bool, int]:
    """返回目录下某文件的 (是否存在, 字节数)；不存在时字节数为 0。"""
    target = directory / name
    if not target.is_file():
        return False, 0
    return True, target.stat().st_size


def describe_model_files(path: str | Path, kind: str) -> dict[str, Any]:
    """返回模型目录、实际权重文件名与字节数、伴随文件事实（供真实 smoke 落盘证据）。kind: bge-m3 | reranker。"""
    if kind == "bge-m3":
        label, candidates, required = "BGE-M3", _M3_WEIGHT_FILES, _M3_REQUIRED_FILES
    elif kind == "reranker":
        label, candidates, required = "BGE-Reranker-Large", _RERANKER_WEIGHT_FILES, _RERANKER_REQUIRED_FILES
    else:
        raise RagModelError(f"未知模型类型: {kind!r}（只支持 bge-m3 / reranker）")
    directory = _validate_model_dir(path, label)
    weights = _find_weights_file(directory, label, candidates)
    sparse_exists, sparse_bytes = _file_fact(directory, "sparse_linear.pt")
    colbert_exists, colbert_bytes = _file_fact(directory, "colbert_linear.pt")
    config_exists, config_bytes = _file_fact(directory, "config.json")
    return {
        "path": str(directory),
        "weights_file": weights.name,
        "weights_bytes": weights.stat().st_size,
        "sparse_linear_pt_exists": sparse_exists,
        "sparse_linear_pt_bytes": sparse_bytes,
        "colbert_linear_pt_exists": colbert_exists,
        "colbert_linear_pt_bytes": colbert_bytes,
        "config_json_exists": config_exists,
        "config_json_bytes": config_bytes,
        "missing_required_files": _find_missing_required_files(directory, required),
    }


def _resolve_device(device: str | None) -> tuple[str, bool]:
    """规范化设备并返回 (device, use_fp16)；CUDA 不可用/未知设备抛 RagModelError。"""
    dev = str(device or "cpu").strip().lower() or "cpu"
    if dev == "cpu":
        return dev, False
    if dev.startswith("cuda"):
        try:
            import torch
        except Exception as exc:  # noqa: BLE001 - 依赖缺失要转成可读错误
            raise RagModelError(f"EMBEDDING_DEVICE={dev} 但 torch 不可用: {type(exc).__name__}") from exc
        if not torch.cuda.is_available():
            raise RagModelError(
                f"EMBEDDING_DEVICE={dev} 但当前 PyTorch 无可用 CUDA 设备（torch.cuda.is_available()=False）"
            )
        return dev, True
    raise RagModelError(f"EMBEDDING_DEVICE 非法: {dev!r}（只支持 cpu / cuda / cuda:N）")


def _wrap_load_error(label: str, exc: BaseException) -> RagModelError:
    """把底层加载异常包装成带可读原因、已脱敏截断的 RagModelError。"""
    if isinstance(exc, RagModelError):
        return exc
    return RagModelError(f"{label} 加载失败（{type(exc).__name__}）: {redact_text(str(exc))[:240]}")


# --------------------------------------------------------------------------- #
# 张量/字典转换辅助
# --------------------------------------------------------------------------- #
def _normalize_dense(vec: Any, expected_dim: int, label: str) -> list[float]:
    """把 numpy/list 向量转成定长 L2 归一化 Python float 列表；维度不符抛 RagModelError。"""
    raw = vec.tolist() if hasattr(vec, "tolist") else list(vec)
    values = [float(v) for v in raw]
    if len(values) != expected_dim:
        raise RagModelError(f"{label} 稠密向量维度异常: 期望 {expected_dim}，实际 {len(values)}")
    norm = math.sqrt(sum(v * v for v in values)) or 1.0
    return [round(v / norm, 8) for v in values]


def _normalize_sparse(weights: Any) -> dict[str, float]:
    """把 lexical_weights（token_id → 权重）转成 str→float 字典，过滤非正权重。"""
    if not weights:
        return {}
    out: dict[str, float] = {}
    items = weights.items() if hasattr(weights, "items") else enumerate(weights)
    for key, value in items:
        try:
            weight = float(value)
        except (TypeError, ValueError):
            continue
        if weight > 0.0:
            out[str(key)] = round(weight, 8)
    return out


# --------------------------------------------------------------------------- #
# 默认加载器（延迟导入 FlagEmbedding/torch，模块导入阶段保持轻量）
# --------------------------------------------------------------------------- #
def _default_m3_loader(directory: Path, device: str, use_fp16: bool) -> Any:
    """默认 BGE-M3 加载器：仅从本地目录加载，不联网下载。"""
    from FlagEmbedding import BGEM3FlagModel

    return BGEM3FlagModel(str(directory), use_fp16=use_fp16, devices=device)


def _default_reranker_loader(directory: Path, device: str, use_fp16: bool) -> Any:
    """默认 BGE-Reranker-Large 加载器：normalize=True 输出 sigmoid 0–1 分。"""
    from FlagEmbedding import FlagReranker

    return FlagReranker(str(directory), use_fp16=use_fp16, devices=device, normalize=True)


# --------------------------------------------------------------------------- #
# BGE-M3 嵌入实现
# --------------------------------------------------------------------------- #
class BGE_M3Embedder:
    """BGE-M3 真实嵌入：稠密 1024 维 + 稀疏 lexical_weights（懒加载 + 文本哈希缓存）。"""

    backend = BGE_M3_BACKEND
    dim = BGE_M3_DIM

    def __init__(
        self,
        model_path: str | Path,
        *,
        device: str = "cpu",
        batch_size: int = 16,
        model_loader: Callable[[Path, str, bool], Any] | None = None,
    ) -> None:
        self.model_dir = _validate_model_dir(model_path, "BGE-M3")
        # 先校验主权重（保持既有“缺少可用权重文件”口径），再校验 sparse/colbert/config/tokenizer 伴随文件
        self.weights_file = _find_weights_file(self.model_dir, "BGE-M3", _M3_WEIGHT_FILES)
        _validate_required_files(self.model_dir, "BGE-M3", _M3_REQUIRED_FILES, "bge-m3")
        self.device, self._use_fp16 = _resolve_device(device)
        self.batch_size = max(1, int(batch_size))
        self._model_loader = model_loader
        self._model: Any | None = None
        self._encode_cache: dict[str, tuple[list[float], dict[str, float]]] = {}
        self._lock = threading.Lock()
        self.encode_calls = 0
        self.cache_hits = 0

    def warmup(self) -> None:
        """显式加载模型（加载失败抛 RagModelError，由上层显式降级）。"""
        with self._lock:
            self._ensure_model()

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        loader = self._model_loader or _default_m3_loader
        try:
            self._model = loader(self.model_dir, self.device, self._use_fp16)
        except Exception as exc:  # noqa: BLE001 - 所有加载失败统一转 RagModelError
            raise _wrap_load_error("BGE-M3", exc) from exc
        return self._model

    def _encode_missing(self, texts: Sequence[str]) -> None:
        """对未命中缓存的文本调用模型编码，结果写回缓存（缓存上限 4096 条）。"""
        model = self._ensure_model()
        try:
            output = model.encode(
                list(texts),
                batch_size=self.batch_size,
                return_dense=True,
                return_sparse=True,
                return_colbert_vecs=False,
            )
        except Exception as exc:  # noqa: BLE001 - 推理失败必须可读上抛
            raise RagModelError(
                f"BGE-M3 编码失败（{type(exc).__name__}）: {redact_text(str(exc))[:240]}"
            ) from exc
        self.encode_calls += 1
        if not isinstance(output, dict):
            raise RagModelError("BGE-M3 编码返回结构异常：期望 dict")
        dense_raw = output.get("dense_vecs")
        sparse_raw = output.get("lexical_weights")
        if dense_raw is None or sparse_raw is None:
            raise RagModelError("BGE-M3 编码返回缺少 dense_vecs 或 lexical_weights")
        dense_rows = dense_raw.tolist() if hasattr(dense_raw, "tolist") else list(dense_raw)
        sparse_rows = list(sparse_raw)
        if len(dense_rows) != len(texts) or len(sparse_rows) != len(texts):
            raise RagModelError(
                f"BGE-M3 编码返回条数不匹配: texts={len(texts)} dense={len(dense_rows)} sparse={len(sparse_rows)}"
            )
        # 缓存上限收紧到 >= 4096 触发清空，避免无限增长
        if len(self._encode_cache) >= 4096:
            self._encode_cache.clear()
        for text, dense, sparse in zip(texts, dense_rows, sparse_rows):
            self._encode_cache[text] = (
                _normalize_dense(dense, self.dim, "BGE-M3"),
                _normalize_sparse(sparse),
            )

    def _encode(self, texts: Sequence[str]) -> list[tuple[list[float], dict[str, float]]]:
        """按文本缓存编码；输出保持输入顺序。"""
        if not texts:
            return []
        with self._lock:
            missing: list[str] = []
            pending: set[str] = set()
            for text in texts:
                key = str(text)
                if key in self._encode_cache:
                    self.cache_hits += 1
                elif key not in pending:
                    pending.add(key)
                    missing.append(key)
            if missing:
                self._encode_missing(missing)
            return [self._encode_cache[str(text)] for text in texts]

    def embed_documents(self, texts: Sequence[str]) -> tuple[list[list[float]], list[dict[str, float]]]:
        encoded = self._encode([str(t) for t in texts])
        return [d for d, _ in encoded], [s for _, s in encoded]

    def embed_query(self, text: str) -> tuple[list[float], dict[str, float]]:
        dense, sparse = self._encode([str(text)])[0]
        return list(dense), dict(sparse)


# --------------------------------------------------------------------------- #
# BGE-Reranker-Large 重排实现
# --------------------------------------------------------------------------- #
class BGE_Reranker:
    """BGE-Reranker-Large 真实重排：sigmoid 归一化 0–1 分（懒加载）。"""

    backend = BGE_RERANKER_BACKEND

    def __init__(
        self,
        model_path: str | Path,
        *,
        device: str = "cpu",
        reranker_loader: Callable[[Path, str, bool], Any] | None = None,
    ) -> None:
        self.model_dir = _validate_model_dir(model_path, "BGE-Reranker-Large")
        # 先校验主权重，再校验 config/tokenizer 必需文件
        self.weights_file = _find_weights_file(self.model_dir, "BGE-Reranker-Large", _RERANKER_WEIGHT_FILES)
        _validate_required_files(self.model_dir, "BGE-Reranker-Large", _RERANKER_REQUIRED_FILES, "reranker")
        self.device, self._use_fp16 = _resolve_device(device)
        self._reranker_loader = reranker_loader
        self._model: Any | None = None
        self._lock = threading.Lock()
        self.score_calls = 0
        self.pair_count = 0

    def warmup(self) -> None:
        """显式加载模型（加载失败抛 RagModelError，由上层显式降级）。"""
        with self._lock:
            self._ensure_model()

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        loader = self._reranker_loader or _default_reranker_loader
        try:
            self._model = loader(self.model_dir, self.device, self._use_fp16)
        except Exception as exc:  # noqa: BLE001 - 所有加载失败统一转 RagModelError
            raise _wrap_load_error("BGE-Reranker-Large", exc) from exc
        return self._model

    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        """对 (query, text) 逐对打分，返回 0–1 分（已 clamp，防止数值越界）。"""
        items = [str(t) for t in texts]
        if not items:
            return []
        with self._lock:
            model = self._ensure_model()
            pairs = [(str(query), text) for text in items]
            try:
                raw = model.compute_score(pairs)
            except Exception as exc:  # noqa: BLE001 - 推理失败必须可读上抛
                raise RagModelError(
                    f"BGE-Reranker-Large 打分失败（{type(exc).__name__}）: {redact_text(str(exc))[:240]}"
                ) from exc
        if hasattr(raw, "tolist"):
            raw = raw.tolist()
        if isinstance(raw, (int, float)):
            values = [float(raw)]
        elif isinstance(raw, (list, tuple)):
            values = [float(v) for v in raw]
        else:
            raise RagModelError(f"BGE-Reranker-Large 返回类型异常: {type(raw).__name__}")
        if len(values) != len(items):
            raise RagModelError(
                f"BGE-Reranker-Large 返回条数不匹配: texts={len(items)} scores={len(values)}"
            )
        self.score_calls += 1
        self.pair_count += len(items)
        return [round(min(1.0, max(0.0, v)), 8) for v in values]


# --------------------------------------------------------------------------- #
# 进程内加载入口 + 缓存（供 knowledge 工厂与 smoke 脚本共用）
# --------------------------------------------------------------------------- #
def load_bge_providers(
    bge_m3_model_path: str | Path,
    bge_reranker_path: str | Path,
    *,
    device: str = "cpu",
) -> tuple[BGE_M3Embedder, BGE_Reranker]:
    """校验路径并加载 BGE-M3 + BGE-Reranker-Large（按目录/设备缓存，同一进程只加载一次）。"""
    m3_dir = _validate_model_dir(bge_m3_model_path, "BGE-M3")
    reranker_dir = _validate_model_dir(bge_reranker_path, "BGE-Reranker-Large")
    dev = str(device or "cpu").strip().lower() or "cpu"
    key = (str(m3_dir.resolve()), str(reranker_dir.resolve()), dev)
    with _CACHE_LOCK:
        cached = _PROVIDER_CACHE.get(key)
        if cached is not None:
            return cached
        embedder = BGE_M3Embedder(m3_dir, device=dev)
        reranker = BGE_Reranker(reranker_dir, device=dev)
        embedder.warmup()
        reranker.warmup()
        _PROVIDER_CACHE[key] = (embedder, reranker)
        logger.info(
            "BGE 模型加载完成 embedding_backend=%s reranker_backend=%s device=%s dim=%s",
            embedder.backend,
            reranker.backend,
            dev,
            embedder.dim,
        )
        return embedder, reranker


def clear_bge_provider_cache() -> None:
    """清空进程内模型缓存（测试隔离用；不会卸载已加载的 torch 模块）。"""
    with _CACHE_LOCK:
        _PROVIDER_CACHE.clear()
