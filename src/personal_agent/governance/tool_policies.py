"""Deployment policy contributions. Each gateway owns its own limiter state."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from personal_agent.kernel.contracts.tool import (
    ToolArtifact,
    ToolDefinition,
    ToolGovernance,
)
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext

RateCheck = Callable[[ToolDefinition, ToolGatewayContext], bool]


@dataclass(frozen=True, slots=True)
class ToolPolicy:
    timeout: Callable[[ToolGovernance], float | None] | None = None
    retry: Callable[[ToolGovernance, int, ToolArtifact], float | None] | None = None
    rate: Callable[[], RateCheck] | None = None


_T = TypeVar("_T")


def _single(values: list[_T], name: str) -> _T | None:
    if len(values) > 1:
        raise ValueError(f"工具{name}策略重复装配")
    return values[0] if values else None


class ToolLimits:
    def __init__(self, policies: list[ToolPolicy]) -> None:
        self.timeout = _single([p.timeout for p in policies if p.timeout is not None], "超时")
        self.retry = _single([p.retry for p in policies if p.retry is not None], "重试")
        self.rate = _single([p.rate for p in policies if p.rate is not None], "限流")
