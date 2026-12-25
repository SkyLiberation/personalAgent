"""Private per-program dispatch journal. Never replay these records as tool requests."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import SessionId, TurnId


class ProgramIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    principal_digest: str
    session_id: SessionId
    turn_id: TurnId
    invocation_id: str
    parent_call_id: str


class DispatchStart(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: Literal["tool/ptc-dispatch-start"] = "tool/ptc-dispatch-start"
    program: ProgramIdentity
    sub_call_id: str = Field(min_length=1)
    name: str
    arguments: dict[str, JsonValue]


DispatchStatus = Literal["succeeded", "failed", "rejected", "unknown", "handoff", "interrupted"]


class DispatchResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: Literal["tool/ptc-dispatch"] = "tool/ptc-dispatch"
    sub_call_id: str = Field(min_length=1)
    status: DispatchStatus
    # Keep the acceptance envelope only. Gateway audit owns the full tool result.
    receipt: dict[str, JsonValue] | None = None


@dataclass(frozen=True, slots=True)
class DispatchJournal:
    directory: Path

    def path(self, program: ProgramIdentity) -> Path:
        return self.directory / (canonical_digest(program) + ".jsonl")

    def append(self, program: ProgramIdentity, event: DispatchStart | DispatchResult) -> None:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.path(program).open("ab") as stream:
            stream.write(event.model_dump_json().encode() + b"\n")
