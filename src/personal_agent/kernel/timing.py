"""Monotonic timestamps that can be compared after a Journal reload."""

from os import getpid
from time import perf_counter
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


_CLOCK_ID = uuid4().hex


class ProcessInstant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    clock_id: str
    seconds: float = Field(ge=0, allow_inf_nan=False)

    @classmethod
    def now(cls) -> "ProcessInstant":
        return cls(clock_id=f"{_CLOCK_ID}:{getpid()}", seconds=perf_counter())

    def milliseconds_since(self, earlier: "ProcessInstant | None") -> float | None:
        if earlier is None or self.clock_id != earlier.clock_id or self.seconds < earlier.seconds:
            return None
        return (self.seconds - earlier.seconds) * 1000
