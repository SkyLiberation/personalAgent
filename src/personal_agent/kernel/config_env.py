from __future__ import annotations

import json
from pathlib import Path
import shutil
from typing import Any

from dotenv import load_dotenv
from pydantic import TypeAdapter
from personal_agent.kernel.contracts.answer_result import AnswerResultConfig
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.contracts.tool import ConversationToolProfile
from personal_agent.kernel.mcp_names import mcp_tool_name
from personal_agent.kernel.model_provider import ModelProvider, resolve_model_provider

from personal_agent.kernel.config_models import (
    DEFAULT_GENERATIVE_MODEL,
    DEFAULT_WEB_ORIGINS,
    DeferredWorkConfig,
    EnterpriseKnowledgeConfig,
    FeishuConfig,
    FirecrawlConfig,
    GPTResearcherA2AConfig,
    LangSmithConfig,
    InteractionLoopConfig,
    MCPConfig,
    MCPServerConfig,
    MCPToolConfig,
    ModelCapacityConfig,
    OpenAIConfig,
    PolicyConfig,
    SessionModelRouteConfig,
    SkillScopesConfig,
    StructuredConfig,
    WebApiConfig,
    WebSearchConfig,
    WorkspaceChangesConfig,
)


def _parse_generation_extra(name: str) -> dict[str, Any] | None:
    """Unset inherits; an explicit object replaces; malformed input is refused."""
    import os

    raw = os.getenv(name)
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must contain a JSON object") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{name} must contain a JSON object")
    return value


def settings_from_env(settings_cls: type):
    import os

    if not _as_bool(os.getenv("PYTHON_DOTENV_DISABLED", "false")):
        load_dotenv(override=True)
    structured_api_key = (
        os.getenv("STRUCTURED_API_KEY")
        or os.getenv("ROUTER_API_KEY")
        or os.getenv("OPENAI_API_KEY")
    )
    structured_base_url = (
        os.getenv("STRUCTURED_BASE_URL")
        or os.getenv("ROUTER_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
    )
    structured_model = (
        os.getenv("STRUCTURED_MODEL")
        or os.getenv("ROUTER_MODEL")
        or DEFAULT_GENERATIVE_MODEL
    )
    structured_provider = os.getenv("STRUCTURED_PROVIDER") or None
    structured_extra_body = _parse_generation_extra("STRUCTURED_EXTRA_BODY")
    if structured_extra_body is None:
        structured_extra_body = _parse_generation_extra("ROUTER_EXTRA_BODY")
    if structured_extra_body is None:
        structured_extra_body = {}

    def generation_binding(provider_env: str, extra_env: str, endpoint: str | None,
                           model: str) -> tuple[ModelProvider, dict[str, Any]]:
        same_endpoint = (endpoint or "").rstrip("/") == (structured_base_url or "").rstrip("/")
        declared = os.getenv(provider_env) or (structured_provider if same_endpoint else None)
        provider = resolve_model_provider(endpoint, declared)
        extra = _parse_generation_extra(extra_env)
        if extra is None:
            same_binding = (same_endpoint and model == structured_model
                            and provider == resolve_model_provider(structured_base_url, structured_provider))
            extra = dict(structured_extra_body) if same_binding else {}
        return provider, extra

    openai_base_url = os.getenv("OPENAI_BASE_URL") or structured_base_url
    openai_model = os.getenv("OPENAI_MODEL") or structured_model
    openai_provider, openai_extra_body = generation_binding(
        "OPENAI_PROVIDER", "OPENAI_EXTRA_BODY", openai_base_url, openai_model)
    tool_call_limit = os.getenv("PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS", "12").strip().lower()
    return settings_cls(
        answer_result=AnswerResultConfig.model_validate_json(
            os.getenv("PERSONAL_AGENT_ANSWER_RESULT", '{}')
        ),
        conversation_tools=ConversationToolProfile.model_validate_json(
            os.getenv("PERSONAL_AGENT_CONVERSATION_TOOLS", '{}')
        ),
        deferred_work=DeferredWorkConfig.model_validate_json(os.getenv("PERSONAL_AGENT_DEFERRED_WORK", '{}')),
        data_dir=Path(os.getenv("PERSONAL_AGENT_DATA_DIR", "./data")),
        log_level=os.getenv("PERSONAL_AGENT_LOG_LEVEL", "INFO"),
        default_user=os.getenv("PERSONAL_AGENT_DEFAULT_USER", "default"),
        postgres_url=os.getenv("PERSONAL_AGENT_POSTGRES_URL"),
        action_diagnostics_reveal_field_names=_as_bool(
            os.getenv(
                "PERSONAL_AGENT_ACTION_DIAGNOSTICS_REVEAL_FIELD_NAMES",
                "false",
            )
        ),
        url_capture_provider=(
            os.getenv("PERSONAL_AGENT_URL_CAPTURE_PROVIDER")
            or ("firecrawl" if os.getenv("FIRECRAWL_API_KEY") else "builtin")
        )
        .strip()
        .lower(),
        interaction_loop=InteractionLoopConfig(
            policy_revision=os.getenv(
                "PERSONAL_AGENT_INTERACTION_POLICY_REVISION", "interaction-loop-v1"
            ),
            max_model_turns=int(
                os.getenv("PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS", "8")
            ),
            max_tool_calls=None if tool_call_limit == "unlimited" else int(tool_call_limit),
            max_agent_calls=int(
                os.getenv("PERSONAL_AGENT_INTERACTION_MAX_AGENT_CALLS", "4")
            ),
            max_total_tokens=int(
                os.getenv("PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS", "32000")
            ),
            max_concurrency=int(
                os.getenv("PERSONAL_AGENT_INTERACTION_MAX_CONCURRENCY", "4")
            ),
        ),
        retrieval_experiment_config_path=(
            Path(os.environ["PERSONAL_AGENT_RETRIEVAL_EXPERIMENT_CONFIG"])
            if os.getenv("PERSONAL_AGENT_RETRIEVAL_EXPERIMENT_CONFIG")
            else None
        ),
        prompt_language=os.getenv("PERSONAL_AGENT_PROMPT_LANGUAGE", "zh"),
        skill_root=Path(skill_root) if (skill_root := os.getenv("PERSONAL_AGENT_SKILL_ROOT")) else None,
        skill_scopes=SkillScopesConfig.model_validate_json(os.getenv("PERSONAL_AGENT_SKILL_SCOPES") or "{}"),
        bash_execution_config_path=(
            Path(os.environ["PERSONAL_AGENT_BASH_EXECUTION_CONFIG"])
            if os.getenv("PERSONAL_AGENT_BASH_EXECUTION_CONFIG")
            else None
        ),
        openai=OpenAIConfig(
            provider=openai_provider,
            api_key=os.getenv("OPENAI_API_KEY") or structured_api_key,
            base_url=openai_base_url,
            model=openai_model,
            small_model=os.getenv("OPENAI_SMALL_MODEL") or structured_model,
            timeout_seconds=float(
                os.getenv("PERSONAL_AGENT_OPENAI_TIMEOUT_SECONDS", "30")
            ),
            max_retries=int(os.getenv("PERSONAL_AGENT_OPENAI_MAX_RETRIES", "2")),
            capacity=_parse_model_capacity_env("OPENAI_MODEL_CAPACITY"),
            extra_body=openai_extra_body,
        ),
        structured=StructuredConfig(
            provider=resolve_model_provider(structured_base_url, structured_provider),
            api_key=structured_api_key,
            base_url=structured_base_url,
            model=structured_model,
            timeout_seconds=float(
                os.getenv("PERSONAL_AGENT_STRUCTURED_TIMEOUT_SECONDS")
                or os.getenv("PERSONAL_AGENT_ROUTER_TIMEOUT_SECONDS", "60")
            ),
            max_retries=int(
                os.getenv("PERSONAL_AGENT_STRUCTURED_MAX_RETRIES")
                or os.getenv("PERSONAL_AGENT_ROUTER_MAX_RETRIES", "2")
            ),
            output_transport=os.getenv("STRUCTURED_OUTPUT_TRANSPORT", "json_object"),
            extra_body=structured_extra_body,
            capacity=_parse_model_capacity_env("STRUCTURED_MODEL_CAPACITY"),
        ),
        session_model_routes=TypeAdapter(tuple[SessionModelRouteConfig, ...]).validate_json(
            os.getenv("PERSONAL_AGENT_SESSION_MODEL_ROUTES", "[]")
        ),
        session_model_default_principals=TypeAdapter(tuple[AuthenticatedPrincipal, ...] | None).validate_json(
            os.getenv("PERSONAL_AGENT_SESSION_MODEL_DEFAULT_PRINCIPALS", "null")
        ),
        firecrawl=FirecrawlConfig(
            api_key=os.getenv("FIRECRAWL_API_KEY"),
            base_url=os.getenv("FIRECRAWL_BASE_URL", "https://api.firecrawl.dev"),
            timeout_ms=int(os.getenv("FIRECRAWL_TIMEOUT_MS", "60000")),
        ),
        gpt_researcher_a2a=GPTResearcherA2AConfig(
            enabled=_as_bool(
                os.getenv("PERSONAL_AGENT_GPT_RESEARCHER_A2A_ENABLED", "false")
            ),
            endpoint=os.getenv(
                "PERSONAL_AGENT_GPT_RESEARCHER_A2A_ENDPOINT",
                "http://127.0.0.1:18001/a2a",
            ),
            agent_card_url=os.getenv(
                "PERSONAL_AGENT_GPT_RESEARCHER_A2A_AGENT_CARD_URL",
                "http://127.0.0.1:18001/.well-known/agent-card.json",
            ),
            timeout_seconds=float(
                os.getenv("PERSONAL_AGENT_GPT_RESEARCHER_A2A_TIMEOUT_SECONDS", "240")
            ),
            report_type=os.getenv(
                "PERSONAL_AGENT_GPT_RESEARCHER_A2A_REPORT_TYPE", "research_report"
            ),
            report_source=os.getenv(
                "PERSONAL_AGENT_GPT_RESEARCHER_A2A_REPORT_SOURCE", "web"
            ),
            tone=os.getenv("PERSONAL_AGENT_GPT_RESEARCHER_A2A_TONE", "Objective"),
            max_search_results=_parse_optional_int(
                os.getenv("PERSONAL_AGENT_GPT_RESEARCHER_A2A_MAX_SEARCH_RESULTS", "")
            ),
            max_concurrent_runs=int(
                os.getenv(
                    "PERSONAL_AGENT_GPT_RESEARCHER_A2A_MAX_CONCURRENT_RUNS",
                    "4",
                )
            ),
        ),
        web_search=WebSearchConfig(
            provider=os.getenv("PERSONAL_AGENT_WEB_SEARCH_PROVIDER", "anysearch"),
            api_key=os.getenv("PERSONAL_AGENT_WEB_SEARCH_API_KEY"),
            base_url=os.getenv("PERSONAL_AGENT_WEB_SEARCH_BASE_URL"),
            timeout_ms=int(os.getenv("PERSONAL_AGENT_WEB_SEARCH_TIMEOUT_MS", "60000")),
            allowed_domains=tuple(
                d.strip()
                for d in os.getenv(
                    "PERSONAL_AGENT_WEB_SEARCH_ALLOWED_DOMAINS", ""
                ).split(",")
                if d.strip()
            ),
        ),
        feishu=FeishuConfig(
            enabled=_as_bool(os.getenv("PERSONAL_AGENT_FEISHU_ENABLED", "false")),
            app_id=os.getenv("FEISHU_APP_ID"),
            app_secret=os.getenv("FEISHU_APP_SECRET"),
            base_url=os.getenv("FEISHU_BASE_URL", "https://open.feishu.cn"),
            use_default_user=_as_bool(
                os.getenv("PERSONAL_AGENT_FEISHU_USE_DEFAULT_USER", "true")
            ),
        ),
        web=WebApiConfig(
            owner_key=os.getenv("PERSONAL_AGENT_WEB_OWNER_KEY", "").strip() or None,
            admin_key=os.getenv("PERSONAL_AGENT_WEB_ADMIN_KEY", "").strip() or None,
            origins=_parse_csv(os.environ["PERSONAL_AGENT_WEB_ORIGINS"])
            if "PERSONAL_AGENT_WEB_ORIGINS" in os.environ else DEFAULT_WEB_ORIGINS,
            development_origin=os.getenv("PERSONAL_AGENT_WEB_DEV_ORIGIN", "").strip() or None,
            rate_limit_requests=int(
                os.getenv("PERSONAL_AGENT_RATE_LIMIT_REQUESTS", "60")
            ),
            rate_limit_window_seconds=int(
                os.getenv("PERSONAL_AGENT_RATE_LIMIT_WINDOW_SECONDS", "60")
            ),
        ),
        langsmith=LangSmithConfig(
            enabled=_as_bool(os.getenv("PERSONAL_AGENT_LANGSMITH_ENABLED", "false")),
            api_key=os.getenv("LANGSMITH_API_KEY"),
            endpoint=os.getenv("LANGSMITH_ENDPOINT", "https://api.smith.langchain.com"),
            project=os.getenv(
                "PERSONAL_AGENT_LANGSMITH_PROJECT",
                os.getenv("LANGSMITH_PROJECT", "personal-agent-dev"),
            ),
            workspace_id=os.getenv("LANGSMITH_WORKSPACE_ID"),
            upload_inputs=_as_bool(
                os.getenv("PERSONAL_AGENT_TRACE_UPLOAD_INPUTS", "false")
            ),
            sample_rate=float(os.getenv("PERSONAL_AGENT_TRACE_SAMPLE_RATE", "1.0")),
        ),
        mcp=_mcp_config_from_env(),
        workspace_changes=(
            WorkspaceChangesConfig.model_validate_json(raw_workspace)
            if (raw_workspace := os.getenv("PERSONAL_AGENT_WORKSPACE_CHANGES")) else None
        ),
        enterprise_knowledge=EnterpriseKnowledgeConfig(
            raw_roots=tuple(
                Path(item)
                for item in _parse_csv(
                    os.getenv(
                        "PERSONAL_AGENT_ENTERPRISE_KNOWLEDGE_RAW_ROOTS",
                        "D:/mySoft/workspace/personalWiki/raw",
                    )
                )
            ),
            raw_file_globs=_parse_csv(
                os.getenv("PERSONAL_AGENT_ENTERPRISE_KNOWLEDGE_RAW_GLOBS", "*.md")
            ),
            raw_max_file_bytes=int(
                os.getenv(
                    "PERSONAL_AGENT_ENTERPRISE_KNOWLEDGE_RAW_MAX_FILE_BYTES", "2000000"
                )
            ),
        ),
        policy=PolicyConfig(
            deny_users=_parse_csv(os.getenv("PERSONAL_AGENT_POLICY_DENY_USERS", "")),
            allow_users=_parse_csv(os.getenv("PERSONAL_AGENT_POLICY_ALLOW_USERS", "")),
            deny_sources=_parse_csv(
                os.getenv("PERSONAL_AGENT_POLICY_DENY_SOURCES", "")
            ),
            allow_sources=_parse_csv(
                os.getenv("PERSONAL_AGENT_POLICY_ALLOW_SOURCES", "")
            ),
            deny_tools=_parse_csv(os.getenv("PERSONAL_AGENT_POLICY_DENY_TOOLS", "")),
            deny_scopes=_parse_csv(os.getenv("PERSONAL_AGENT_POLICY_DENY_SCOPES", "")),
            require_confirmation_for_high_risk=_as_bool(
                os.getenv("PERSONAL_AGENT_POLICY_CONFIRM_HIGH_RISK", "true")
            ),
        ),
    )


def _as_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_csv(raw: str) -> tuple[str, ...]:
    """Parse a comma-separated env value into a tuple of trimmed tokens."""
    if not raw.strip():
        return ()
    return tuple(token.strip() for token in raw.split(",") if token.strip())


def _parse_model_capacity_env(name: str) -> ModelCapacityConfig | None:
    import os

    raw = (os.getenv(name) or "").strip()
    if not raw:
        return None
    try:
        return ModelCapacityConfig.model_validate_json(raw)
    except ValueError:
        raise ValueError(
            f"{name} must contain a valid model capacity JSON object"
        ) from None


def _parse_json_env(name: str) -> dict[str, Any]:
    """Parse a JSON-object env var into a dict; empty/invalid yields {}."""
    import json
    import os

    raw = (os.getenv(name) or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _parse_optional_int(raw: str | None) -> int | None:
    value = (raw or "").strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _parse_mcp_config(raw: str) -> MCPConfig:
    """Read the deployment mapping without copying credential values into errors."""
    from pydantic import ValidationError

    if not raw.strip():
        return MCPConfig()
    try:
        return MCPConfig.model_validate_json(raw)
    except ValidationError as exc:
        locations = ", ".join(
            ".".join(map(str, error["loc"])) or "<root>"
            for error in exc.errors(include_input=False, include_context=False)
        )
        raise ValueError(f"Invalid PERSONAL_AGENT_MCP_SERVERS configuration at {locations}.") from None


def _mcp_config_from_env() -> MCPConfig:
    """Parse generic MCP config and append opt-in first-party presets."""
    import os

    config = _parse_mcp_config(os.getenv("PERSONAL_AGENT_MCP_SERVERS", ""))
    presets = tuple(
        server
        for server in (
            _github_mcp_server_from_env(),
            _notion_mcp_server_from_env(),
        )
        if server is not None
    )
    if not presets:
        return config
    servers = list(config.servers)
    existing_ids = {server.server_id for server in servers}
    for preset in presets:
        if preset.server_id in existing_ids:
            continue
        servers.append(preset)
        existing_ids.add(preset.server_id)
    return MCPConfig(
        enabled=True,
        servers=tuple(servers),
    )


def _github_mcp_server_from_env() -> MCPServerConfig | None:
    """Build the official GitHub MCP server preset when explicitly enabled."""
    import os

    if not _as_bool(os.getenv("PERSONAL_AGENT_GITHUB_MCP_ENABLED", "false")):
        return None
    token_env = os.getenv("PERSONAL_AGENT_GITHUB_MCP_TOKEN_ENV", "GITHUB_PAT")
    image = os.getenv(
        "PERSONAL_AGENT_GITHUB_MCP_IMAGE",
        "ghcr.io/github/github-mcp-server",
    )
    command = os.getenv("PERSONAL_AGENT_GITHUB_MCP_COMMAND", "docker")
    args = _parse_json_list_env("PERSONAL_AGENT_GITHUB_MCP_ARGS")
    if not args:
        args = (
            "run",
            "-i",
            "--rm",
            "-e",
            "GITHUB_PERSONAL_ACCESS_TOKEN",
            "-e",
            "GITHUB_READ_ONLY",
            image,
        )
    server_id = os.getenv("PERSONAL_AGENT_GITHUB_MCP_SERVER_ID", "github")
    tools = tuple(
        _github_mcp_tool_config(server_id, name)
        for name in _parse_csv(
            os.getenv(
                "PERSONAL_AGENT_GITHUB_MCP_TOOLS",
                "search_code,get_file_contents,search_repositories",
            )
        )
    )
    return MCPServerConfig(
        server_id=server_id,
        transport="stdio",
        command=command,
        args=args,
        env={
            "GITHUB_PERSONAL_ACCESS_TOKEN": f"${{{token_env}}}",
            "GITHUB_READ_ONLY": os.getenv("PERSONAL_AGENT_GITHUB_MCP_READ_ONLY", "1"),
        },
        timeout_seconds=float(
            os.getenv("PERSONAL_AGENT_GITHUB_MCP_TIMEOUT_SECONDS", "20")
        ),
        tools=tools,
    )


def _github_mcp_tool_config(server_id: str, remote_name: str) -> MCPToolConfig:
    capability_by_remote = {
        "search_code": {
            "semantic_domains": ("codebase",),
            "resource_types": ("repository", "file", "code"),
            "operations": ("search",),
            "freshness_profile": "near_realtime",
            "provider_priority": 20,
            "examples": (
                {
                    "user_task": "在 github/github-mcp-server 里 search_code 是在哪里实现的？",
                    "tool": mcp_tool_name(server_id, "search_code"),
                },
            ),
        },
        "get_file_contents": {
            "semantic_domains": ("codebase", "docs"),
            "resource_types": ("repository", "file"),
            "operations": ("read",),
            "freshness_profile": "near_realtime",
            "provider_priority": 20,
            "examples": (
                {
                    "user_task": "读取 github/github-mcp-server 的 README.md",
                    "tool": mcp_tool_name(server_id, "get_file_contents"),
                },
            ),
        },
        "search_repositories": {
            "semantic_domains": ("codebase", "repository_discovery"),
            "resource_types": ("repository",),
            "operations": ("search",),
            "freshness_profile": "near_realtime",
            "provider_priority": 30,
            "examples": (
                {
                    "user_task": "搜索 GitHub 上 stars:>10000 topic:agent language:python 的仓库",
                    "tool": mcp_tool_name(server_id, "search_repositories"),
                },
            ),
        },
    }
    capability = capability_by_remote.get(remote_name)
    if capability is None:
        raise ValueError("The GitHub preset accepts only its declared read tools.")
    return MCPToolConfig(
        remote_name=remote_name,
        business_role="enterprise_knowledge_search",
        semantic_domains=capability.get("semantic_domains", ("codebase",)),
        resource_types=capability.get("resource_types", ("repository",)),
        operations=capability.get("operations", ("search",)),
        trust_level="scoped",
        credential_mode="delegated_token",
        data_egress_class="content",
        attestation_status="pinned",
        freshness_profile=capability.get("freshness_profile", "near_realtime"),
        output_contract="ToolResult",
        evidence_contract="provider_output",
        failure_semantics="return_typed_failure",
        provider_priority=capability.get("provider_priority"),
        examples=capability.get("examples", ()),
        exposure="public_agent",
        risk_level="low",
        side_effects=("external_network",),
        permission_scope="github:repo:read",
        audit_required=True,
        timeout_seconds=20.0,
        business_effect="read",
        concurrency="parallel",
        retry_safe=True,
        max_retries=1,
        retry_backoff_seconds=0.2,
        rate_limit_per_minute=30,
        allowed_domains=("github.com",),
    )


def _notion_mcp_server_from_env() -> MCPServerConfig | None:
    """Build the Notion MCP server preset when explicitly enabled."""
    import os

    if not _as_bool(os.getenv("PERSONAL_AGENT_NOTION_MCP_ENABLED", "false")):
        return None
    token_env = os.getenv("PERSONAL_AGENT_NOTION_MCP_TOKEN_ENV", "NOTION_TOKEN")
    command = os.getenv("PERSONAL_AGENT_NOTION_MCP_COMMAND") or (
        shutil.which("npx.cmd") or shutil.which("npx") or "npx"
    )
    args = _parse_json_list_env("PERSONAL_AGENT_NOTION_MCP_ARGS")
    if not args:
        args = ("-y", "@notionhq/notion-mcp-server")
    server_id = os.getenv("PERSONAL_AGENT_NOTION_MCP_SERVER_ID", "notion")
    tools = tuple(
        _notion_mcp_tool_config(server_id, name)
        for name in _parse_csv(
            os.getenv(
                "PERSONAL_AGENT_NOTION_MCP_TOOLS",
                "API-post-search,API-retrieve-page-markdown",
            )
        )
    )
    return MCPServerConfig(
        server_id=server_id,
        transport="stdio",
        command=command,
        args=args,
        env={
            "NOTION_TOKEN": f"${{{token_env}}}",
        },
        timeout_seconds=float(
            os.getenv("PERSONAL_AGENT_NOTION_MCP_TIMEOUT_SECONDS", "20")
        ),
        tools=tools,
    )


def _notion_mcp_tool_config(server_id: str, remote_name: str) -> MCPToolConfig:
    capability_by_remote = {
        "API-post-search": {
            "semantic_domains": ("personal_knowledge", "docs"),
            "resource_types": ("page", "data_source"),
            "operations": ("search",),
            "provider_priority": 20,
            "examples": (
                {
                    "user_task": "在 Notion 里搜索 Orion 项目的会议纪要",
                    "tool": mcp_tool_name(server_id, "API-post-search"),
                },
            ),
        },
        "API-retrieve-page-markdown": {
            "semantic_domains": ("personal_knowledge", "docs"),
            "resource_types": ("page",),
            "operations": ("read",),
            "provider_priority": 20,
            "examples": (
                {
                    "user_task": "读取 Notion 页面并总结内容",
                    "tool": mcp_tool_name(server_id, "API-retrieve-page-markdown"),
                },
            ),
        },
    }
    capability = capability_by_remote.get(remote_name)
    if capability is None:
        raise ValueError("The Notion preset accepts only its declared read tools.")
    return MCPToolConfig(
        remote_name=remote_name,
        business_role="enterprise_knowledge_search",
        semantic_domains=capability.get("semantic_domains", ("personal_knowledge",)),
        resource_types=capability.get("resource_types", ("page",)),
        operations=capability.get("operations", ("search",)),
        trust_level="scoped",
        credential_mode="delegated_token",
        data_egress_class="content",
        attestation_status="pinned",
        freshness_profile="near_realtime",
        output_contract="ToolResult",
        evidence_contract="provider_output",
        failure_semantics="return_typed_failure",
        provider_priority=capability.get("provider_priority"),
        examples=capability.get("examples", ()),
        exposure="public_agent",
        risk_level="low",
        side_effects=("external_network",),
        permission_scope="notion:workspace:read",
        audit_required=True,
        timeout_seconds=20.0,
        business_effect="read",
        concurrency="parallel",
        retry_safe=True,
        max_retries=1,
        retry_backoff_seconds=0.2,
        rate_limit_per_minute=30,
        allowed_domains=("notion.so", "api.notion.com"),
    )


def _parse_json_list_env(name: str) -> tuple[str, ...]:
    import json
    import os

    raw = (os.getenv(name) or "").strip()
    if not raw:
        return ()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(str(item) for item in parsed)
