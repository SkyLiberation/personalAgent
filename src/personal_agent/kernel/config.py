from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from personal_agent.kernel.contracts.answer_result import AnswerResultConfig
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, UnqualifiedUserId
from personal_agent.kernel.contracts.tool import ConversationToolProfile

from personal_agent.kernel.config_models import (
    _StrictBase,
    DeferredWorkConfig,
    EnterpriseKnowledgeConfig,
    FeishuConfig,
    FirecrawlConfig,
    GPTResearcherA2AConfig,
    LangSmithConfig,
    InteractionLoopConfig,
    MCPConfig,
    OpenAIConfig,
    PolicyConfig,
    SessionModelRouteConfig,
    SkillScopesConfig,
    StructuredConfig,
    WebApiConfig,
    WebSearchConfig,
    WorkspaceChangesConfig,
)


class Settings(_StrictBase):
    data_dir: Path = Path("./data")
    log_level: str = "INFO"
    prompt_language: str = "zh"
    default_user: UnqualifiedUserId = "default"
    postgres_url: str | None = None
    url_capture_provider: Literal["firecrawl", "builtin"] = "builtin"
    action_diagnostics_reveal_field_names: bool = False
    retrieval_experiment_config_path: Path | None = None
    bash_execution_config_path: Path | None = None
    skill_root: Path | None = None
    skill_scopes: SkillScopesConfig = Field(default_factory=SkillScopesConfig)
    answer_result: AnswerResultConfig = Field(default_factory=AnswerResultConfig)
    conversation_tools: ConversationToolProfile = Field(default_factory=ConversationToolProfile)

    openai: OpenAIConfig = Field(default_factory=OpenAIConfig)
    structured: StructuredConfig = Field(default_factory=StructuredConfig)
    session_model_default_principals: tuple[AuthenticatedPrincipal, ...] | None = None
    session_model_routes: tuple[SessionModelRouteConfig, ...] = ()
    firecrawl: FirecrawlConfig = Field(default_factory=FirecrawlConfig)
    gpt_researcher_a2a: GPTResearcherA2AConfig = Field(default_factory=GPTResearcherA2AConfig)
    interaction_loop: InteractionLoopConfig = Field(default_factory=InteractionLoopConfig)
    web_search: WebSearchConfig = Field(default_factory=WebSearchConfig)
    feishu: FeishuConfig = Field(default_factory=FeishuConfig)
    web: WebApiConfig = Field(default_factory=WebApiConfig)
    langsmith: LangSmithConfig = Field(default_factory=LangSmithConfig)
    mcp: MCPConfig = Field(default_factory=MCPConfig)
    workspace_changes: WorkspaceChangesConfig | None = None
    enterprise_knowledge: EnterpriseKnowledgeConfig = Field(default_factory=EnterpriseKnowledgeConfig)
    policy: PolicyConfig = Field(default_factory=PolicyConfig)
    deferred_work: DeferredWorkConfig = Field(default_factory=DeferredWorkConfig)

    @property
    def web_search_available(self) -> bool:
        return bool(self.web_search.api_key)

    @classmethod
    def from_env(cls) -> "Settings":
        from personal_agent.kernel.config_env import settings_from_env

        return settings_from_env(cls)
