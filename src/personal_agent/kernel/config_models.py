from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, model_validator
from personal_agent.kernel.model_provider import ModelProvider, resolve_model_provider

from personal_agent.kernel.contracts.capability_values import (
    AttestationStatus,
    CapabilityOperation,
    CapabilityTrustLevel,
    CredentialMode,
    DataEgressClass,
    FreshnessProfile,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.contracts.tool import AgentPreset, ConversationToolProfile, PluginName, RiskLevel, SideEffectType, ToolExposure

DEFAULT_GENERATIVE_MODEL = "mimo-v2.6-flash"


class _StrictBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


CORE_PLUGINS = (
    "agent", "agent-loop", "tools", "llm", "system-prompt", "session-data", "session-projection", "session-store",
)
DEFAULT_TOOL_PLUGINS = (
    "tool-registry-native", "tool-timeout-policy", "tool-retry", "tool-rate-limit", "tool-result-spill",
)
DEFAULT_MODEL_PLUGINS = (
    "llm-retry", "llm-openai-compatible", "llm-deepseek", "llm-minimax", "llm-mimo",
)
DEFAULT_PLUGINS = (
    "web-read", "artifacts", "web-search", "tool-goal", "command-goal", "experiment",
    "bash", "tool-jobs", "skill-bundled", "skill-filesystem", "tool-skill",
    "workspace", "tool-fs", "tool-fs-search",
    "user-approval", "tool-todo", "plan-mode", "tool-ask-user", "tool-restrict-execution",
    "agent-communication", "agent-team", "tool-agent-team", "delegation", "gpt-researcher", "mcp",
    "history", "compaction-tool-result-pruner",
)


class PluginSpec(_StrictBase):
    """Raw configuration belongs to the installed package and is validated at composition."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    name: PluginName
    config: dict[str, JsonValue] = Field(default_factory=dict, repr=False)

    @model_validator(mode="before")
    @classmethod
    def short_name(cls, value: object) -> object:
        return {"name": value} if isinstance(value, str) else value


class Preset(_StrictBase):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: PluginName
    plugins: tuple[PluginSpec, ...]
    children: tuple[PluginName, ...] | None = None
    external_agents: tuple[PluginName, ...] | None = None
    tools: ConversationToolProfile = Field(default_factory=ConversationToolProfile)

    @model_validator(mode="after")
    def validate_members(self):
        AgentPreset.unique_plugins(self.names)
        if "agent-communication" in self.names and "delegation" not in self.names:
            raise ValueError("成员通信需要同一预设提供 delegation")
        if "tool-agent-team" in self.names and "agent-communication" not in self.names:
            raise ValueError("任务板工具需要同一预设提供 agent-communication")
        if self.external_agents is not None:
            if "delegation" not in self.names or len(set(self.external_agents)) != len(self.external_agents):
                raise ValueError("外部成员须由委派预设选择且不得重复")
        if self.children is not None:
            if "delegation" not in self.names:
                raise ValueError("只有装配 delegation 的主预设可以声明 children")
            if len(set(self.children)) != len(self.children):
                raise ValueError("同一主预设不能重复声明成员")
        return self

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(item.name for item in self.plugins)

    def binding(self, limit: ConversationToolProfile | None = None) -> AgentPreset:
        digest = canonical_digest([item.model_dump(mode="json") for item in self.plugins])
        return AgentPreset(id=self.id, plugins=self.names, children=self.children, config_digest=digest,
                           external_agents=self.external_agents,
                           tools=self.tools if limit is None else limit.restrict(self.tools))


class Profile(_StrictBase):
    """Installed packages and trusted role allow-lists, in declaration order."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    tool_plugins: tuple[PluginName, ...] = DEFAULT_TOOL_PLUGINS
    model_plugins: tuple[PluginName, ...] = DEFAULT_MODEL_PLUGINS
    subagent_plugins: tuple[PluginName, ...] = ("subagent-spawn", "subagent-external")
    session_persistence: PluginName = "session-persistence-jsonl"
    plugins: tuple[PluginName, ...] = DEFAULT_PLUGINS
    presets: tuple[Preset, ...] = ()
    roots: tuple[PluginName, ...] = ()

    @model_validator(mode="after")
    def validate_selections(self):
        if self.session_persistence in (*CORE_PLUGINS, *self.model_plugins, *self.tool_plugins, *self.plugins):
            raise ValueError("会话存储插件须由部署独立选择")
        AgentPreset.unique_plugins(self.tool_plugins)
        if ("tool-registry-ptc" in self.tool_plugins) != ("ptc-runtime-node" in self.tool_plugins):
            raise ValueError("tool-registry-ptc 与 ptc-runtime-node 必须配套装入 tool_plugins")
        if set(self.tool_plugins).intersection((*CORE_PLUGINS, *self.model_plugins, *self.plugins)):
            raise ValueError("工具基础插件必须独立装配")
        AgentPreset.unique_plugins(self.model_plugins)
        if set(self.model_plugins).intersection((*CORE_PLUGINS, *self.plugins)):
            raise ValueError("模型插件须独立装配，不能重复声明为核心或角色插件")
        AgentPreset.unique_plugins(self.plugins)
        AgentPreset.unique_plugins(("subagent", *self.subagent_plugins))
        if set(("subagent", *self.subagent_plugins)).intersection(
            (*CORE_PLUGINS, *self.plugins, *self.model_plugins, *self.tool_plugins, self.session_persistence)
        ):
            raise ValueError("子 Agent 运行时与执行插件须由部署独立装配")
        if "tool-agent-team" in self.plugins and "agent-team" not in self.plugins:
            raise ValueError("tool-agent-team 需要部署安装 agent-team")
        if "agent-team" in self.plugins and "agent-communication" not in self.plugins:
            raise ValueError("agent-team 需要部署安装 agent-communication")
        if "agent-communication" in self.plugins and "delegation" not in self.plugins:
            raise ValueError("agent-communication 需要部署安装 delegation")
        if not self.presets and not self.roots:
            return self
        ids = {preset.id for preset in self.presets}
        roots = set(self.roots)
        if not roots or len(roots) != len(self.roots) or len(ids) != len(self.presets) or not roots <= ids:
            raise ValueError("预设名和主预设名单各自不得重复，至少开放一个已定义的主预设")
        members = {name for p in self.presets if p.id in roots for name in p.children or ()}
        if members != ids - roots or "local" in members:
            raise ValueError("主预设的成员名单必须恰好覆盖所有非主预设，local 保留给继承模式")
        for preset in self.presets:
            if unknown := set(preset.names).difference(self.plugins):
                raise ValueError(f"预设 {preset.id} 包含未安装的插件 {sorted(unknown)}")
            if preset.id in members and (preset.children is not None or preset.external_agents is not None
                                         or preset.tools.allow is None):
                raise ValueError("具名成员必须显式指定 tools.allow，且不能再指定成员")
        return self

    @property
    def installed_plugins(self) -> tuple[PluginName, ...]:
        """Host infrastructure is always installed, independent of preset grants."""
        packages = (*CORE_PLUGINS, *self.model_plugins, *self.tool_plugins, self.session_persistence, *self.plugins)
        if "delegation" in self.plugins:
            packages = (*packages, "subagent", *self.subagent_plugins)
        return tuple(dict.fromkeys(packages))

    @property
    def compositions(self) -> tuple[Preset, ...]:
        return self.presets or (Preset(id="profile", plugins=tuple(PluginSpec(name=n) for n in self.plugins)),)

    @property
    def root_ids(self) -> tuple[str, ...]:
        return self.roots or ("profile",)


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
    timeout_seconds: float = Field(default=60.0, gt=0, allow_inf_nan=False)
    stream_idle_timeout_seconds: float = Field(default=300.0, gt=0, allow_inf_nan=False)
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
    job_result_delivery: Literal["wakeup", "quiet"] = "wakeup"
    max_result_wakeups: int = Field(default=4, ge=0)
    max_job_workers: int = Field(default=2, ge=1)
    deadline_seconds: int = Field(default=1_200, ge=1)
    max_active_agents: int = Field(default=8, ge=1)
    max_active_jobs: int = Field(default=2, ge=1)
    workspace_dir: Path | None = None
    tool_workspace_root: str = "/workspace"
    # Only deployment-reviewed, exact string arguments that name every affected file.
    workspace_writers: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    workspace_readers: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    workspace_handles: dict[str, DeferredWorkspaceHandleConfig] = Field(default_factory=dict)
    child_read_tools: tuple[str, ...] | None = None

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
