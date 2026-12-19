"""日志 / 错误 / 聊天文本统一脱敏（P0-G2-5 / CFG-10 / CFG-11）。

口径：
- 字段名命中 api_key / secret / token / password / passwd / pwd / encrypt_key /
  private_key / access_key / credential / authorization（大小写混合、嵌套 dict 同样命中）
  → 配置校验直接拒绝；日志/快照/文本统一替换为 `[redacted]`；
- URL 内嵌凭据（`scheme://user:pass@host`、`?token=...`）、Authorization/Bearer、
  `key=value` 赋值、常见密钥形态（sk-… / ghp_… / AKIA… / JWT …）一律脱敏；
- 日志文本整体截断到 max_len（默认 4096 字符），先脱敏再截断，避免截断泄露半截密钥；
- 绝不回显原始密钥值。
"""
from __future__ import annotations

import re
from typing import Any

REDACTED = "[redacted]"
DEFAULT_LOG_MAX_LEN = 4096

# 字段名命中即视为密钥类字段（大小写/下划线/连字符混合均命中）。
# 注意：token 按词边界匹配（token / access_token / auth_token / token_count 命中；
# 计量字段 max_tokens / input_tokens / tokens 不误伤）。
SECRET_KEY_RE = re.compile(
    r"(api[_-]?key|apikey|secret|password|passwd|pwd|encrypt[_-]?key|"
    r"private[_-]?key|access[_-]?key|credential|authorization|"
    r"token$|(?:^|[_-])token(?:$|[_-])|token(?:[A-Z]|[_-]))",
    re.IGNORECASE,
)

_AUTH_HEADER_RE = re.compile(
    r"(?i)\b(authorization\s*[:=]\s*)(?:bearer\s+)?[^\s,;\"']+"
)
_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{4,}")
# URL 内嵌凭据：贪婪匹配到 host 前最后一个 @（兼容密码里含 @ 的场景）
_URL_USERINFO_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^\s/]+)@(?=[^\s/@]+)")
_QUERY_PARAM_RE = re.compile(
    r"(?i)([?&](?:token|access_token|refresh_token|api[_-]?key|apikey|key|secret|"
    r"password|passwd|sig|signature|auth|credential)=)(?!\[redacted\])([^&\s\"'<>]+)"
)
_KV_RE = re.compile(
    r"""(?ix)
    (["']?(?:api[_-]?key|apikey|secret[_-]?key|secret|token|password|passwd|pwd|encrypt[_-]?key|
    private[_-]?key|access[_-]?key|credential)["']?\s*[:=]\s*)
    (["']?)
    (?!\[redacted\])
    ([^\s,;&"'\]\}]+)
    (\2)
    """
)
_TOKEN_SHAPE_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|ghp_[A-Za-z0-9]{10,}|gho_[A-Za-z0-9]{10,}|"
    r"AKIA[0-9A-Z]{12,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,})"
)


def is_secret_key(key: Any) -> bool:
    """字段名是否属于密钥类（大小写混合、下划线/连字符、camelCase 都命中）。

    按词切分后判断：token / secret / password / passwd / pwd / credential /
    authorization 作为完整词命中；api_key / apikey / encrypt_key / private_key /
    access_key 以去分隔符形式命中。max_tokens / tokens / input_tokens 等计量字段不误伤。
    """
    raw = str(key)
    joined = re.sub(r"[^a-z0-9]", "", raw.lower())
    if not joined:
        return False
    if any(
        word in joined
        for word in (
            "password",
            "passwd",
            "pwd",
            "secret",
            "credential",
            "authorization",
            "apikey",
            "encryptkey",
            "privatekey",
            "accesskey",
        )
    ):
        return True
    # token 按词处理：token / access_token / token_count / refreshToken 命中；
    # 计量字段 max_tokens / input_tokens / tokens 不误伤（以 tokens 结尾）。
    return "token" in joined and not joined.endswith("tokens")


def find_secret_fields(obj: Any, prefix: str = "") -> list[str]:
    """递归返回所有密钥类字段路径（只给路径，不回显值）。"""
    found: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if is_secret_key(key):
                found.append(path)
                continue
            found.extend(find_secret_fields(value, path))
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            found.extend(find_secret_fields(item, f"{prefix}[{idx}]"))
    return found


def redact_str(text: str) -> str:
    """对任意文本做模式脱敏（不截断）。"""
    if not isinstance(text, str):
        text = str(text)
    out = _AUTH_HEADER_RE.sub(r"\1" + REDACTED, text)
    out = _BEARER_RE.sub(r"\1" + REDACTED, out)
    out = _URL_USERINFO_RE.sub(r"\1" + REDACTED + "@", out)
    out = _QUERY_PARAM_RE.sub(r"\1" + REDACTED, out)
    out = _KV_RE.sub(r"\1\2" + REDACTED + r"\4", out)
    out = _TOKEN_SHAPE_RE.sub(REDACTED, out)
    return out


def redact_text(text: str, max_len: int = DEFAULT_LOG_MAX_LEN) -> str:
    """日志/错误输出统一入口：先脱敏再截断，输出总长度不超过 max_len 字符。"""
    out = redact_str(str(text))
    if max_len and len(out) > max_len:
        suffix = "…[truncated]"
        if max_len <= len(suffix):
            out = out[:max_len]
        else:
            out = out[: max_len - len(suffix)] + suffix
    return out


def redact_value(obj: Any) -> Any:
    """递归脱敏任意 JSON 形态的数据：密钥类字段 → [redacted]；字符串做模式脱敏。"""
    if isinstance(obj, dict):
        return {
            k: (REDACTED if is_secret_key(k) else redact_value(v))
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return [redact_value(v) for v in obj]
    if isinstance(obj, str):
        return redact_str(obj)
    return obj


__all__ = [
    "DEFAULT_LOG_MAX_LEN",
    "REDACTED",
    "find_secret_fields",
    "is_secret_key",
    "redact_str",
    "redact_text",
    "redact_value",
]
