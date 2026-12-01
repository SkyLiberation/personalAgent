from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from personal_agent.application.capture.providers.web_search import WebSearchProvider
from personal_agent.application.capture.web_source import WebSearchArgs, WebSearchOutput
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.tool_result import ToolResultContract, ToolResultRendering, ToolResultView
from personal_agent.kernel.evidence import EvidenceItem
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import create_prompt_catalog
from personal_agent.tools.base import governance_extras, tool_response, tool_success


def _render_search(output: WebSearchOutput) -> ToolResultRendering:
    return ToolResultRendering(
        offload_body=output.model_dump_json(exclude={"query", "limit"}),
        offloaded_data=output.model_copy(update={"results": ()}).model_dump(mode="json"),
        view=ToolResultView(
            query={"query": output.query, "limit": output.limit},
            hide_data_fields=("query", "limit"), hide_evidence=True,
        ),
    )


WEB_SEARCH_RESULT = ToolResultContract(WebSearchOutput.model_validate, _render_search, definition_ref="web-search-result.v1")


def build_web_search_tool(
    settings: Settings, provider: WebSearchProvider,
    *, prompts: PromptCatalog | None = None,
) -> BaseTool:
    prompts = prompts if prompts is not None else create_prompt_catalog(settings.prompt_language)
    description = prompts.get("web_search.description")

    @tool(
        "web_search",
        description=description.render(version=description.version),
        args_schema=WebSearchArgs,
        response_format="content_and_artifact",
        extras=governance_extras(
            business_effect="read", concurrency="parallel", retry_safe=True, group="network",
            exposure="public_agent", risk_level="low",
            side_effects=("external_network",), permission_scope="network:read",
            timeout_seconds=60.0, max_retries=1, retry_backoff_seconds=0.5,
            rate_limit_per_minute=30,
            allowed_domains=tuple(settings.web_search.allowed_domains),
        ),
    )
    def web_search(query: str, limit: int = 5):
        results = provider.search(query, limit=limit)
        evidence = [
            EvidenceItem(
                source_type="web", source_id=result.url, title=result.title,
                snippet=result.snippet, url=result.url,
                metadata={"source": result.source, "published_at": result.published_at},
            )
            for result in results if result.url
        ]
        output = WebSearchOutput(query=query, limit=limit, results=tuple(results))
        return tool_response(tool_success(output.model_dump(mode="json"), evidence))

    web_search.extras = {**(web_search.extras or {}), "result_contract": WEB_SEARCH_RESULT}
    return web_search
