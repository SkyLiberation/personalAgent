"""The serial, host-controlled boundary between programs and registered tools."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Program(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    code: str = Field(min_length=1)
    description: str = Field(min_length=1)
    timeoutMs: int = Field(default=120_000, ge=1, le=600_000)


@dataclass(frozen=True, slots=True)
class ProgramScope:
    principal: str
    session: str
    turn: str
    bindings: str


class ToolReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: JsonValue = None
    error: str | None = None


Dispatch = Callable[[str, dict[str, JsonValue], float], ToolReply]


class ProgramError(Exception):
    """An isolated program stopped without producing a usable result."""


class ProgramRuntime(Protocol):
    def run(self, scope: ProgramScope, program: Program, names: tuple[str, ...], dispatch: Dispatch) -> str: ...
