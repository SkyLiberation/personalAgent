"""Wire-independent session creation contracts."""

from pydantic import AwareDatetime, BaseModel, ConfigDict

from personal_agent.kernel.contracts.scope import SessionId
from personal_agent.kernel.contracts.tool import PluginName
from personal_agent.plugins.core.session_data.identity import RequestId


class CreateSession(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    client_request_id: RequestId
    preset: PluginName | None = None


class CreatedSession(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    session_id: SessionId
    preset: PluginName
    created_at: AwareDatetime
