"""Shared identity and record contract for local team operations."""

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import SessionId


class BoardRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


@dataclass(frozen=True)
class TeamMember:
    root: ParentTaskBinding
    session_id: SessionId

    @property
    def lead(self) -> bool:
        return self.session_id == self.root.session_id
