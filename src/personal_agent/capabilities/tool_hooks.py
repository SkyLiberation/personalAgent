"""One preset's trusted tool stages. Observers cannot replace an execution receipt."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, TypeVar

from personal_agent.capabilities.events import ToolExecution
from personal_agent.kernel.contracts.tool import ToolArtifact, ToolBindingIdentity
from personal_agent.kernel.subscriptions import notify, serial, waterfall

_T = TypeVar("_T")
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ToolInvocation:
    operation: ToolExecution
    kind: Literal["gateway", "local", "control"]
    arguments_json: str = field(repr=False)
    binding: ToolBindingIdentity | None = None
    attempt: int = 1


@dataclass(frozen=True, slots=True)
class ToolCompletion:
    call: ToolInvocation
    status: str
    result_json: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class ToolHooks:
    pre_execute: Callable[[ToolInvocation], str | None] | None = None
    execute: Callable[[ToolInvocation, Callable[[], None]], None] | None = None
    post_execute: Callable[[ToolCompletion], None] | None = None
    check_result: Callable[[ToolExecution, ToolArtifact], str | None] | None = None


class ToolStages:
    def __init__(self, hooks: list[ToolHooks]) -> None:
        self._before = tuple(h.pre_execute for h in hooks if h.pre_execute is not None)
        self._around = tuple(h.execute for h in hooks if h.execute is not None)
        self._after = tuple(h.post_execute for h in hooks if h.post_execute is not None)
        self.checks = tuple(h.check_result for h in hooks if h.check_result is not None)

    def invoke(
        self, describe: Callable[[], ToolInvocation], execute: Callable[[], _T],
        reject: Callable[[str], _T], report: Callable[[ToolInvocation, _T], ToolCompletion],
        after_error: Callable[[_T], _T] | None = None,
    ) -> _T:
        if not (self._before or self._around or self._after):
            return execute()
        call = describe()
        result: _T | None = None
        completed: ToolCompletion | None = None
        failure: BaseException | None = None

        def proceed() -> None:
            nonlocal result, completed, failure
            try:
                result = execute()
            except BaseException as error:
                failure = error
                notify(self._after, ToolCompletion(call, "error"))
                raise
            if self._after:
                try:
                    completed = report(call, result)
                except Exception:
                    _LOGGER.exception("工具观察信息生成失败")
                    completed = ToolCompletion(call, "completed")

        try:
            denial = serial(self._before, call)
            if denial is not None:
                result = reject(denial or "工具策略拒绝调用")
            else:
                waterfall(self._around, call, proceed)
        except Exception:
            if failure is not None:
                raise failure
            _LOGGER.exception("工具执行扩展失败")
            if result is None:
                result = reject("工具执行前的策略处理失败")
            elif after_error is not None:
                result = after_error(result)
        if failure is not None:
            raise failure
        if result is None:
            result = reject("工具包装器未委托执行")
        notify(self._after, completed or ToolCompletion(call, "not_executed"))
        return result
