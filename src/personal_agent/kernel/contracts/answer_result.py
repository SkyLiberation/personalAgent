"""Deployment-owned answer composition, shared by configuration and run binding."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, StrictBool, model_serializer


class ConversationAnswerSegment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: str = Field(min_length=1, description="The body text delivered directly to the user.")


class AnswerProtocolVersion(StrEnum):
    MARKDOWN_STATUS = "markdown-status-v1"


class AnswerResultConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    test_mode: StrictBool = False

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler):
        data = handler(self)
        # Preserve the identity of earlier ordinary-mode evaluation configurations.
        if not self.test_mode:
            data.pop("test_mode", None)
        return data
