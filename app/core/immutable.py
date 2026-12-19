"""只读不可变工具：FrozenDict / deep_freeze / thaw。

用于配置快照与运行时配置缓存（P0-G2-2 / CFG-15）：
- 读到的配置对象递归只读（dict → FrozenDict，list → tuple，dataclass frozen=True）；
- 任何嵌套赋值/删除/更新一律抛 TypeError（pydantic frozen 模型赋属性抛 ValidationError）；
- 调用方需要修改时显式 thaw()/copy，且不影响缓存中的冻结对象；
- FrozenDict 继承 dict：Pydantic 可正常序列化 JSON（可回放）。
"""
from __future__ import annotations

from typing import Any


class FrozenDict(dict):
    """只读 dict：行为与 dict 等价（可 JSON 序列化/比较），任何修改抛 TypeError。"""

    def _readonly(self, *args: Any, **kwargs: Any) -> Any:
        raise TypeError("配置快照只读不可变：请显式 thaw()/copy 后再修改")

    __setitem__ = _readonly  # type: ignore[assignment]
    __delitem__ = _readonly  # type: ignore[assignment]
    clear = _readonly  # type: ignore[assignment]
    pop = _readonly  # type: ignore[assignment]
    popitem = _readonly  # type: ignore[assignment]
    setdefault = _readonly  # type: ignore[assignment]
    update = _readonly  # type: ignore[assignment]

    def __ior__(self, other: Any) -> "FrozenDict":  # type: ignore[override]
        self._readonly()
        return self

    def __hash__(self) -> int:  # type: ignore[override]
        # 仅当值的冻结结果可哈希时可用；配置快照通常以 JSON 哈希为准
        return hash(tuple(sorted((k, _hashable(v)) for k, v in self.items())))

    def copy(self) -> dict[str, Any]:
        """显式拷贝：返回可变 dict 深拷贝（不影响冻结对象）。"""
        return {k: thaw(v) for k, v in self.items()}


def _hashable(value: Any) -> Any:
    if isinstance(value, dict):
        return tuple(sorted((k, _hashable(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_hashable(v) for v in value)
    return value


def deep_freeze(obj: Any) -> Any:
    """递归冻结：dict→FrozenDict，list/tuple→tuple，其余原样。"""
    if isinstance(obj, FrozenDict):
        return obj
    if isinstance(obj, dict):
        return FrozenDict({k: deep_freeze(v) for k, v in obj.items()})
    if isinstance(obj, (list, tuple)):
        return tuple(deep_freeze(v) for v in obj)
    return obj


def thaw(obj: Any) -> Any:
    """显式解冻为可变副本：FrozenDict→dict，tuple→list，递归。"""
    if isinstance(obj, dict):
        return {k: thaw(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [thaw(v) for v in obj]
    return obj
