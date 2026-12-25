"""Validated tool results and their pure receipt presentation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter, model_serializer

Result = TypeVar("Result")


class ToolResultView(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str | None = None
    data_as_text: bool = False
    native_only: bool = False
    leading_text: str | None = None
    query: dict[str, JsonValue] | None = None
    hide_data_fields: tuple[str, ...] = ()
    hide_evidence: bool = False
    presentation_error: str | None = None

    @model_serializer(mode="wrap")
    def serialize_presentation(self, handler):
        return {key: value for key, value in handler(self).items()
                if getattr(self, key) != type(self).model_fields[key].default}


class ToolResultRendering(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    inline_data: JsonValue = None
    offloaded_data: dict[str, JsonValue] | None = None
    offload_body: str | None = None
    preview: str | None = None
    view: ToolResultView | None = None
    uses_stream_limits: bool = False


@dataclass(frozen=True, slots=True)
class ToolResultContract(Generic[Result]):
    result_type: type[BaseModel] | TypeAdapter[Result]
    renderer: Callable[[Result], ToolResultRendering]
    renders_failure_data: bool = False
    definition_ref: str = "json-result.v1"

    def validate(self, data: object) -> Result:
        if isinstance(self.result_type, TypeAdapter):
            return self.result_type.validate_python(data)
        return self.result_type.model_validate(data)

    def output_schema(self) -> dict:
        if isinstance(self.result_type, TypeAdapter):
            return self.result_type.json_schema()
        return self.result_type.model_json_schema()

    def render(self, data: object) -> ToolResultRendering:
        return ToolResultRendering.model_validate(self.renderer(self.validate(data)))


_JSON_VALUE = TypeAdapter(JsonValue)


def _render_json(data: JsonValue) -> ToolResultRendering:
    preview = data.get("text") if isinstance(data, dict) else None
    return ToolResultRendering(preview=preview if isinstance(preview, str) else None)


JSON_TOOL_RESULT = ToolResultContract(_JSON_VALUE, _render_json)


def model_result_contract(result_type: type[BaseModel], *, definition_ref: str) -> ToolResultContract[Result]:
    return ToolResultContract(result_type, lambda _: ToolResultRendering(), definition_ref=definition_ref)
