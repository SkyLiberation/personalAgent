"""The server-side origin of one logical tool invocation."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class RuntimeToolOrigin(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["runtime"] = "runtime"


class ModelToolOrigin(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["model"] = "model"
    invocation_id: str = Field(min_length=1)
    parent_call_id: str | None = Field(default=None, min_length=1, exclude_if=lambda value: value is None)


ToolInvocationOrigin = Annotated[RuntimeToolOrigin | ModelToolOrigin, Field(discriminator="kind")]
