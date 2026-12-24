"""Closed storage schema for decoding a turn, independent of the installed providers."""

from typing import Annotated

from pydantic import Field

from .artifact import AcceptedArtifactToolRequest
from .bash import AcceptedBashToolRequest
from .experiment import AcceptedExperimentToolRequest
from .workspace import AcceptedWorkspaceMutation

AcceptedToolRequest = Annotated[
    AcceptedArtifactToolRequest | AcceptedExperimentToolRequest | AcceptedBashToolRequest | AcceptedWorkspaceMutation,
    Field(discriminator="tool_name"),
]
