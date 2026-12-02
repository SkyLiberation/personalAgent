"""Elapsed time between admission and the committed final response on a comparable clock."""

from time import monotonic_ns
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


_PROCESS_CLOCK = uuid4().hex


class TurnTiming(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    clock_id: str
    started_ns: int = Field(ge=0)
    elapsed_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @classmethod
    def start(cls) -> "TurnTiming":
        return cls(clock_id=_PROCESS_CLOCK, started_ns=monotonic_ns())

    def finish(self) -> "TurnTiming":
        if self.clock_id != _PROCESS_CLOCK or self.elapsed_ms is not None:
            return self
        return self.model_copy(update={"elapsed_ms": (monotonic_ns() - self.started_ns) / 1_000_000})
