"""Typed retrieval references and line windows returned by reading tools."""


from pydantic import BaseModel, ConfigDict, Field

from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.application.artifacts.models import ContentDigest, TextPosition


class OffloadedSource(BaseModel):
    """Projection of the execution-owned retrieval envelope; unknown length is incomplete."""

    resource_ref: ResourceRef
    total_lines: int | None = Field(default=None, ge=0)


class FilePathArguments(BaseModel, frozen=True, extra="forbid"):
    file_path: str = Field(min_length=1, max_length=256, description="Use the complete file path from the material or tool receipt.")


class ReturnedSourceLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line: int = Field(ge=1)
    text: str
    start_column: int = Field(default=1, ge=1)
    line_length: int | None = Field(default=None, ge=0)


class SourceReadWindow(BaseModel):
    """Version and line facts of a successful read; surrounding tool metadata is ignored."""

    resource_ref: ResourceRef
    total_lines: int = Field(ge=0)
    lines: tuple[ReturnedSourceLine, ...]
    content_digest: ContentDigest | None = None
    eof_position: TextPosition | None = None
