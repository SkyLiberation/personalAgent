from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from personal_agent.kernel.model_provider import ModelProvider, resolve_model_provider

from personal_agent.kernel.contracts.capability_values import (
    AttestationStatus,
    CapabilityOperation,
    CapabilityTrustLevel,
    CredentialMode,
    DataEgressClass,
    FreshnessProfile,
)
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.contracts.tool import AgentPreset, RiskLevel, SideEffectType, ToolExposure

DEFAULT_GENERATIVE_MODEL = "mimo-v2.6-flash"


class _StrictBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PluginProfile(_StrictBase):
    """Deployment choices only. Session permissions are checked separately."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: tuple[Literal["web", "knowledge", "skills"], ...] = ("web", "knowledge", "skills")
    extensions: tuple[str, ...] = ()

    @model_validator(mode="after")
    def unique_names(self):
        names = self.enabled + self.extensions
        if len(set(names)) != len(names) or any(
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name) for name in names
        ):
            raise ValueError("插件名须有效且不能重复")
        return self


class ModelCapacityConfig(_StrictBase):
    """Explicit Provider/model capacity; independent of per-request policy."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    provider_host: str = Field(min_length=1)
    model: str = Field(min_length=1)
    context_window_tokens: int = Field(gt=0, strict=True)
    max_output_tokens: int = Field(gt=0, strict=True)
    protocol_reserve_tokens: int = Field(default=8192, ge=0, strict=True)

    @model_validator(mode="after")
    def require_input_capacity(self) -> ModelCapacityConfig:
        if (
            self.max_output_tokens + self.protocol_reserve_tokens
            >= self.context_window_tokens
        ):
            raise ValueError("model capacity must reserve space for input")
        if (
            any(ch in self.provider_host for ch in "/:@?#")
            or self.provider_host != self.provider_host.lower().strip()
        ):
            raise ValueError("capacity provider_host must be a lowercase hostname")
        return self


class _ModelEndpointConfig(_StrictBase):
    provider: ModelProvider | None = None
    base_url: str | None = None
    extra_body: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_provider_endpoint(self):
        resolve_model_provider(self.base_url, self.provider)
        return self


class OpenAIConfig(_ModelEndpointConfig):
    api_key: str | None = None
    model: str = DEFAULT_GENERATIVE_MODEL
    small_model: str = DEFAULT_GENERATIVE_MODEL
    timeout_seconds: float = 30.0
    max_retries: int = 2
    capacity: ModelCapacityConfig | None = None


class StructuredConfig(_ModelEndpointConfig):
    """Single config for every JSON-schema / Pydantic structured LLM call."""

    api_key: str | None = None
    model: str = DEFAULT_GENERATIVE_MODEL
    timeout_seconds: float = 60.0
    max_retries: int = 2
    output_transport: Literal["json_schema", "json_object"] = "json_object"
    capacity: ModelCapacityConfig | None = None


class SessionModelRouteConfig(_StrictBase):
    """Deployable public option; the credential is read from its named environment variable."""

    route_id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    label: str = Field(min_length=1, max_length=128)
    credential_env: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    configuration: StructuredConfig
    efforts: tuple[str, ...] | None = None
    allowed_principals: tuple[AuthenticatedPrincipal, ...] | None = None
    trust: Literal["external", "local"] = "external"

    @model_validator(mode="after")
    def validate_model_route(self) -> SessionModelRouteConfig:
        if self.route_id == "default":
            raise ValueError("default model route is configured by structured")
        if self.configuration.api_key is not None:
            raise ValueError("session model route credentials require credential_env")
        if not self.configuration.base_url or not self.configuration.model.strip():
            raise ValueError("session model route requires an endpoint and a model")
        if self.efforts is not None and len(set(self.efforts)) != len(self.efforts):
            raise ValueError("session model route efforts must be unique")
        return self


class FirecrawlConfig(_StrictBase):
    api_key: str | None = None
    base_url: str = "https://api.firecrawl.dev"
    timeout_ms: int = 60000


class WebSearchConfig(_StrictBase):
    provider: str = "anysearch"
    api_key: str | None = None
    base_url: str | None = None
    timeout_ms: int = 60000
    # 外部访问来源白名单（域名后缀）。空表示不限制。
    allowed_domains: tuple[str, ...] = ()


class GPTResearcherA2AConfig(_StrictBase):
    enabled: bool = False
    endpoint: str = "http://127.0.0.1:18001/a2a"
    agent_card_url: str = "http://127.0.0.1:18001/.well-known/agent-card.json"
    timeout_seconds: float = 240.0
    report_type: str = "research_report"
    report_source: str = "web"
    tone: str = "Objective"
    max_search_results: int | None = None
    max_concurrent_runs: int = Field(default=4, ge=1)


class InteractionLoopConfig(_StrictBase):
    policy_revision: str = "interaction-loop-v1"
    max_model_turns: int = Field(default=8, ge=1)
    max_tool_calls: int | None = Field(default=12, ge=0)
    max_agent_calls: int = Field(default=4, ge=0)
    max_total_tokens: int = Field(default=32_000, ge=1)
    max_concurrency: int = Field(default=4, ge=1)


class MCPToolConfig(_StrictBase):
    """Business-facing registration for one remote MCP tool.

    MCP discovery tells us what a server can do. This config says which of those
    raw capabilities become first-class governed tools in this agent runtime.
    """

    remote_name: str = Field(min_length=1)
    business_role: str | None = None
    binding_group_ref: str | None = None
    resource_locator_arg: str | None = None
    model_integer_string_fields: tuple[str, ...] = ()
    semantic_domains: tuple[str, ...] | None = Field(default=None, min_length=1)
    resource_types: tuple[str, ...] | None = Field(default=None, min_length=1)
    operations: tuple[CapabilityOperation, ...] | None = Field(default=None, min_length=1)
    trust_level: CapabilityTrustLevel | None = None
    credential_mode: CredentialMode | None = None
    data_egress_class: DataEgressClass | None = None
    attestation_status: AttestationStatus | None = None
    freshness_profile: FreshnessProfile | None = None
    output_contract: str | None = Field(default=None, min_length=1)
    evidence_contract: str | None = Field(default=None, min_length=1)
    failure_semantics: str | None = Field(default=None, min_length=1)
    provider_priority: int | None = None
    output_schema: dict[str, Any] | None = None
    examples: tuple[dict[str, Any], ...] = ()
    exposure: ToolExposure = "public_agent"
    risk_level: RiskLevel = "low"
    requires_confirmation: bool = False
    approval_visible_arguments: tuple[str, ...] | None = None
    side_effects: tuple[SideEffectType, ...] = ("none",)
    permission_scope: str = Field(default="mcp:tool", min_length=1)
    business_effect: Literal["read", "write", "may_write"] = "may_write"
    concurrency: Literal["parallel", "exclusive"] = "exclusive"
    retry_safe: bool = False
    rollback_supported: bool = False
    audit_required: bool = True
    timeout_seconds: float | None = Field(default=30.0, gt=0, allow_inf_nan=False)
    max_retries: int = Field(default=0, ge=0)
    retry_backoff_seconds: float = Field(default=0.2, ge=0, allow_inf_nan=False)
    rate_limit_per_minute: int | None = Field(default=None, gt=0)
    allowed_domains: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _validate_mapping(self) -> MCPToolConfig:
        if self.remote_name != self.remote_name.strip() or not self.remote_name.strip():
            raise ValueError("MCP remote_name must be nonempty and unpadded.")
        if self.business_effect != "read" and (self.concurrency == "parallel" or self.retry_safe):
            raise ValueError("Only MCP reads can be parallel or retry-safe.")
        if self.business_effect == "read" and set(self.side_effects) - {"none", "read_local", "read_longterm", "external_network"}:
            raise ValueError("MCP read mappings cannot declare a write side effect.")
        if self.max_retries and not self.retry_safe:
            raise ValueError("MCP retries require an explicit retry-safe read.")
        dimensions = (self.semantic_domains, self.resource_types, self.operations, self.trust_level,
                      self.credential_mode, self.data_egress_class, self.attestation_status,
                      self.freshness_profile, self.output_contract, self.evidence_contract, self.failure_semantics)
        if any(value is not None for value in dimensions) and any(value is None for value in dimensions):
            raise ValueError("MCP equivalence selection requires all capability dimensions.")
        return self


class MCPServerConfig(_StrictBase):
    server_id: str = Field(min_length=1)
    transport: Literal["http", "stdio"] = "http"
    endpoint: str | None = None
    command: str | None = None
    args: tuple[str, ...] = ()
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    required: bool = True
    tool_loading: Literal["eager", "on-demand"] = "eager"
    protocol_version: str = "2024-11-05"
    authorization: str | None = None
    timeout_seconds: float = Field(default=15.0, gt=0, allow_inf_nan=False)
    tools: tuple[MCPToolConfig, ...] = ()

    @model_validator(mode="after")
    def _validate_transport(self) -> MCPServerConfig:
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", self.server_id) is None:
            raise ValueError("MCP server_id must contain only letters, digits, dots, underscores or hyphens.")
        if not self.enabled:
            return self
        if self.transport == "stdio":
            if not self.command or self.endpoint or self.headers or self.authorization:
                raise ValueError("MCP stdio requires a command and uses only process configuration.")
            return self
        try:
            url = urlsplit(self.endpoint or "")
            _ = url.port
        except ValueError:
            raise ValueError("MCP HTTP requires a valid HTTP(S) endpoint.") from None
        if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None or url.fragment:
            raise ValueError("MCP HTTP requires a valid HTTP(S) endpoint without URL credentials.")
        if self.command or self.args or self.env:
            raise ValueError("MCP HTTP configuration cannot include process settings.")
        reserved = {"accept", "content-type", "mcp-protocol-version", "mcp-session-id", "host", "content-length"}
        names = tuple(name.lower() for name in self.headers)
        if (
            any(re.fullmatch(r"[!#$%&'*+.^_\x60|~0-9a-z-]+", name) is None for name in names)
            or len(names) != len(set(names)) or reserved.intersection(names)
            or self.authorization and "authorization" in names
        ):
            raise ValueError("MCP HTTP headers conflict with the transport configuration.")
        return self


class MCPConfig(_StrictBase):
    enabled: bool = False
    servers: tuple[MCPServerConfig, ...] = ()


class SkillProjectRoot(_StrictBase):
    session_id: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$")
    root: Path


class SkillScopesConfig(_StrictBase):
    projects: tuple[SkillProjectRoot, ...] = ()

    @model_validator(mode="after")
    def unique_bindings(self) -> "SkillScopesConfig":
        if len({entry.session_id for entry in self.projects}) != len(self.projects):
            raise ValueError("Each Web session can have only one skill project root")
        return self


class EnterpriseKnowledgeConfig(_StrictBase):
    raw_roots: tuple[Path, ...] = (Path("D:/mySoft/workspace/personalWiki/raw"),)
    raw_file_globs: tuple[str, ...] = ("*.md",)
    raw_max_file_bytes: int = 2_000_000


class FeishuConfig(_StrictBase):
    enabled: bool = False
    app_id: str | None = None
    app_secret: str | None = None
    base_url: str = "https://open.feishu.cn"
    use_default_user: bool = True


DEFAULT_WEB_ORIGINS = ("http://127.0.0.1:8000", "http://localhost:8000")


class WebApiConfig(_StrictBase):
    owner_key: SecretStr | None = None
    admin_key: SecretStr | None = None
    session_goal: Literal["enabled", "disabled"] = "enabled"
    origins: tuple[str, ...] = DEFAULT_WEB_ORIGINS
    development_origin: str | None = None
    rate_limit_requests: int = 60
    rate_limit_window_seconds: int = Field(default=60, ge=1)


class DeferredWorkspaceHandleConfig(_StrictBase):
    suffix: str = Field(pattern=r"^\.[a-zA-Z0-9]+$")
    argument: str = Field(min_length=1)


class DeferredWorkConfig(_StrictBase):
    local_agents: bool = False
    agent_presets: tuple[AgentPreset, ...] = ()
    agent_preset: str | None = None
    job_result_delivery: Literal["wakeup", "quiet"] = "wakeup"
    max_result_wakeups: int = Field(default=4, ge=0)
    max_job_workers: int = Field(default=2, ge=1)
    deadline_seconds: int = Field(default=1_200, ge=1)
    max_active_agents: int = Field(default=2, ge=1)
    max_active_jobs: int = Field(default=2, ge=1)
    child_tokens: int = Field(default=8_000, ge=1)
    child_steps: int = Field(default=3, ge=1)
    workspace_dir: Path | None = None
    tool_workspace_root: str = "/workspace"
    # Only deployment-reviewed, exact string arguments that name every affected file.
    workspace_writers: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    workspace_readers: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    workspace_handles: dict[str, DeferredWorkspaceHandleConfig] = Field(default_factory=dict)
    child_read_tools: tuple[str, ...] | None = None

    @model_validator(mode="after")
    def validate_agent_presets(self):
        ids = {preset.id for preset in self.agent_presets}
        if len(ids) != len(self.agent_presets):
            raise ValueError("agent preset ids must be unique")
        if ids or self.agent_preset is not None:
            if not self.local_agents or self.agent_preset not in ids:
                raise ValueError("local delegation requires a registered agent_preset selection")
        return self

    def selected_preset(self) -> AgentPreset | None:
        if self.agent_preset is None:
            return None
        return next(preset for preset in self.agent_presets if preset.id == self.agent_preset)

    @model_validator(mode="after")
    def require_workspace_binding(self):
        if (self.workspace_writers or self.workspace_readers or self.workspace_handles) and self.workspace_dir is None:
            raise ValueError("workspace tool bindings require workspace_dir")
        if any(not names or len(set(names)) != len(names)
               for names in (*self.workspace_writers.values(), *self.workspace_readers.values())):
            raise ValueError("each workspace operation binding requires unique target field names")
        if set(self.child_read_tools or ()) & (set(self.workspace_readers) | set(self.workspace_handles)):
            raise ValueError("workspace reads use their scoped bindings")
        return self


class LangSmithConfig(_StrictBase):
    enabled: bool = False
    api_key: str | None = None
    endpoint: str = "https://api.smith.langchain.com"
    project: str = "personal-agent-dev"
    workspace_id: str | None = None
    upload_inputs: bool = False
    sample_rate: float = 1.0


class PolicyConfig(_StrictBase):
    """Programmable allow/deny overrides for the unified policy engine.

    Empty tuples mean "defer to the code-internal default rules" (current
    behavior). Populate these to pin authorization per user / source / tool /
    scope without changing code.
    """

    deny_users: tuple[str, ...] = ()
    allow_users: tuple[str, ...] = ()
    deny_sources: tuple[str, ...] = ()
    allow_sources: tuple[str, ...] = ()
    deny_tools: tuple[str, ...] = ()
    deny_scopes: tuple[str, ...] = ()
    require_confirmation_for_high_risk: bool = True

    @property
    def restricts_principals(self) -> bool:
        return bool(self.allow_users or self.deny_users)
