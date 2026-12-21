"""共享 Prompt 渲染助手（B1：合并 scenario1/scenario2 重复的 _render_prompt）。"""
from __future__ import annotations

from typing import Any, Callable

from app.core.prompts import PromptError, PromptLoader, RenderedPrompt
from app.skills.base import SkillExecutionError


def render_prompt(
    name: str,
    context: dict[str, Any],
    *,
    loader: PromptLoader,
    ctx: Any = None,
) -> RenderedPrompt:
    """渲染 ``prompts/<name>.jinja2``；模板错误/版本与 manifest 不一致时 fail-closed。"""
    try:
        rendered = loader.render(name, context)
    except PromptError as exc:
        raise SkillExecutionError(
            "PROMPT_ERROR", f"prompt 渲染失败 {name}: {exc.message}", retryable=False
        ) from exc
    expected = ctx.expected_prompt_version if ctx is not None else ""
    if expected and rendered.prompt_version != expected:
        raise SkillExecutionError(
            "PROMPT_VERSION_MISMATCH",
            f"prompt 版本不匹配 {name}: 渲染得到 {rendered.prompt_version}，manifest 期望 {expected}",
            retryable=False,
        )
    return rendered


class PromptRenderer:
    """模块级可调用别名：每次调用读取当前 loader（支持测试 monkeypatch _PROMPT_LOADER）。"""

    def __init__(self, loader_getter: Callable[[], PromptLoader]) -> None:
        self._loader_getter = loader_getter

    def __call__(self, name: str, context: dict[str, Any], ctx: Any = None) -> RenderedPrompt:
        return render_prompt(name, context, loader=self._loader_getter(), ctx=ctx)