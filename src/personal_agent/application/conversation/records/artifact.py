from __future__ import annotations

from typing import Literal

from personal_agent.application.artifacts.models import ArtifactWriteReceipt
from personal_agent.kernel.contracts.resource import ResourceRef

from ..tool_observation import ActionObservation
from personal_agent.plugins.core.tools.requests import WriteArtifactArgs
from .base import Admission


class AcceptedArtifactToolRequest(Admission):
    tool_name: Literal["write_artifact"] = "write_artifact"
    arguments: WriteArtifactArgs
    receipt: ArtifactWriteReceipt | None = None
    failure: ActionObservation | None = None

    @property
    def shared_files(self) -> tuple[ResourceRef, ...]:
        return self.published or ()

    @property
    def published(self) -> tuple[ResourceRef, ...] | None:
        return (self.receipt.resource_ref,) if self.receipt else None

    @property
    def retain_history(self) -> bool:
        return self.receipt is None and self.failure is None
