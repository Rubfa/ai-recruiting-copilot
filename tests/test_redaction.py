"""脱敏与只读结构测试（P0-G2-5 / P0-G9-2 / CFG-10 / CFG-11 / CFG-15）。"""
from __future__ import annotations

import pytest

from app.core.immutable import FrozenDict, deep_freeze, thaw
from app.core.redaction import (
    REDACTED,
    find_secret_fields,
    is_secret_key,
    redact_str,
    redact_text,
    redact_value,
)

pytestmark = [pytest.mark.m0_contract, pytest.mark.unit]


def test_secret_key_names_case_insensitive():
    for key in (
        "api_key",
        "API_KEY",
        "ApiKey",
        "secret",
        "client_secret",
        "token",
        "access_token",
        "password",
        "PASSWD",
        "encrypt_key",
        "private_key",
        "authorization",
        "refreshToken",
        "token_count",
    ):
        assert is_secret_key(key), key
    for key in (
        "model",
        "max_tokens",
        "tokens",
        "input_tokens",
        "timeout_seconds",
        "version",
        "bundle_hash",
    ):
        assert not is_secret_key(key), key


def test_find_secret_fields_nested_and_mixed_case():
    cfg = {
        "llm": {"mode": "mock", "Api_Key": "sk-x"},
        "deep": {"a": [{"pAsSwOrD": "p"}, {"ok": 1}]},
        "list": [{"secret": "s"}, {"token": "t"}],
        "clean": {"b": 1},
    }
    found = find_secret_fields(cfg)
    assert set(found) == {
        "llm.Api_Key",
        "deep.a[0].pAsSwOrD",
        "list[0].secret",
        "list[1].token",
    }
    # 顶层 secret/token 也命中
    assert find_secret_fields({"token": "t", "password": "p"}) == ["token", "password"]
    assert find_secret_fields({"clean": 1}) == []


def test_redact_dict_and_nested_mixed_case_no_original_value():
    data = {
        "llm": {"API_KEY": "sk-supersecret123", "model": "mock"},
        "db": {"password": "hunter2-pass", "host": "localhost"},
        "auth": {"Authorization": "Bearer abc.def.ghi"},
    }
    out = redact_value(data)
    text = repr(out)
    for raw in ("sk-supersecret123", "hunter2-pass", "abc.def.ghi"):
        assert raw not in text
    assert out["llm"]["API_KEY"] == REDACTED
    assert out["db"]["password"] == REDACTED
    assert "Bearer" in out["auth"]["Authorization"] or out["auth"]["Authorization"] == REDACTED
    assert out["llm"]["model"] == "mock"


def test_redact_url_with_token_and_userinfo():
    url_token = "https://api.example.com/v1?api_key=sk-123456&x=1"
    out = redact_str(url_token)
    assert "sk-123456" not in out
    assert "x=1" in out
    assert REDACTED in out

    redis = "redis://:p@ssw0rd@redis.internal:6379/0"
    out2 = redact_str(redis)
    assert "p@ssw0rd" not in out2
    assert "redis://" in out2 and "redis.internal:6379/0" in out2
    assert REDACTED in out2

    # 不得产生双右括号
    assert "]]" not in out and "]]" not in out2


def test_redact_key_value_json_and_bearer_and_sk_shapes():
    payload = (
        '{"api_key": "abc123secret", "password": "pw123", "max_tokens": 512, '
        '"model": "mock"}'
    )
    out = redact_text(payload)
    assert "abc123secret" not in out
    assert "pw123" not in out
    assert '"max_tokens": 512' in out
    assert "mock" in out

    bearer = "Authorization: Bearer eyJhbGciOi.payload.sig"
    out2 = redact_text(bearer)
    assert "eyJhbGciOi" not in out2
    assert REDACTED in out2

    tok = "key is sk-abcdef0123456789ABCDEF and ghp_abcdefghijklmnopqrstuvwxyz0123456789"
    out3 = redact_text(tok)
    assert "sk-abcdef0123456789ABCDEF" not in out3
    assert "ghp_" not in out3


def test_redact_exception_stack_contains_no_secret_raw_value():
    try:
        raise RuntimeError("connect failed: api_key=topsecret999 host=db")
    except RuntimeError as exc:
        out = redact_text(f"{type(exc).__name__}: {exc}")
    assert "topsecret999" not in out
    assert REDACTED in out
    assert "RuntimeError" in out


def test_redact_truncates_to_max_len_after_redaction():
    text = ("x" * 100) + " api_key=secretvalue " + ("y" * 5000)
    out = redact_text(text, max_len=200)
    assert len(out) <= 200
    assert "secretvalue" not in out
    assert REDACTED in out

    huge_secret = "sk-" + "a" * 5000
    out2 = redact_text(huge_secret, max_len=100)
    assert len(out2) <= 100
    assert "a" * 50 not in out2


def test_redact_does_not_double_redact_or_touch_plain_fields():
    text = "api_key=[redacted] timeout=60 max_tokens=512"
    assert redact_text(text) == text
    assert redact_str("hello world") == "hello world"


def test_frozen_dict_rejects_all_mutations_and_thaw_isolated():
    src = {"a": {"b": [1, 2]}, "c": "v"}
    frozen = deep_freeze(src)
    assert isinstance(frozen, FrozenDict)
    assert isinstance(frozen["a"], FrozenDict)
    assert isinstance(frozen["a"]["b"], tuple)
    for op in (
        lambda: frozen.__setitem__("x", 1),
        lambda: frozen.__delitem__("c"),
        lambda: frozen.pop("c"),
        lambda: frozen.popitem(),
        lambda: frozen.clear(),
        lambda: frozen.setdefault("x", 1),
        lambda: frozen.update({"x": 1}),
    ):
        with pytest.raises(TypeError):
            op()
    # 嵌套层也拒绝
    with pytest.raises(TypeError):
        frozen["a"]["b"] = 1
    with pytest.raises(TypeError):
        frozen["a"].update({"z": 1})

    copied = thaw(frozen)
    copied["a"]["b"].append(3)
    copied["x"] = 1
    assert frozen["a"]["b"] == (1, 2)
    assert "x" not in frozen
    # 冻结后原 src 变化不影响 frozen
    src["c"] = "changed"
    assert frozen["c"] == "v"
