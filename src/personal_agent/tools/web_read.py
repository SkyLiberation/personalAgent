from __future__ import annotations

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.capture.ports import CaptureError
from personal_agent.application.capture.service import CaptureService
from personal_agent.application.capture.web_source import (
    MAX_SOURCE_PAYLOAD_BYTES,
    WebReadOutput,
    source_body_text,
)
from personal_agent.kernel.contracts.tool import ToolError
from personal_agent.kernel.contracts.tool_result import ToolResultContract, ToolResultRendering
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.tools.base import governance_extras, tool_response, tool_success, url_allowed


class WebReadArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(
        ..., min_length=8,
        description="需要读取正文的一个 http/https URL，可来自用户、搜索结果或已知来源；不是搜索词。",
    )


def _render_read(output: WebReadOutput) -> ToolResultRendering:
    return ToolResultRendering(
        offload_body=output.source_text,
        offloaded_data=output.model_copy(update={"source_text": ""}).model_dump(mode="json"),
    )


WEB_READ_RESULT = ToolResultContract(WebReadOutput.model_validate, _render_read, definition_ref="web-read-result.v1")


def build_web_read_tool(
    capture_service: CaptureService,
    *, allowed_domains: tuple[str, ...], prompts: PromptCatalog,
) -> BaseTool:
    description = prompts.get("web_read.description")

    @tool(
        "web_read",
        description=description.render(version=description.version),
        args_schema=WebReadArgs,
        response_format="content_and_artifact",
        extras=governance_extras(
            business_effect="read", concurrency="parallel", retry_safe=True, group="network",
            exposure="public_agent", risk_level="low",
            side_effects=("external_network",), permission_scope="network:read",
            timeout_seconds=30.0, max_retries=1, retry_backoff_seconds=0.5,
            rate_limit_per_minute=20, allowed_domains=allowed_domains,
        ),
    )
    def web_read(url: str):
        if not url_allowed(url, allowed_domains):
            raise ToolError(prompts.render('tools.web_read.domain_denied'), kind="permission")
        try:
            captured = capture_service.capture_url(url)
            if not captured.text.strip():
                raise ValueError(prompts.render('tools.web_read.no_body'))
            source_text = source_body_text(captured, max_bytes=MAX_SOURCE_PAYLOAD_BYTES, prompts=prompts)
        except CaptureError as error:
            raise ToolError(prompts.render('tools.web_read.failed', detail=error)) from error
        except (TimeoutError, ConnectionError) as error:
            raise ToolError(prompts.render('tools.web_read.transient', detail=error), kind="transient") from error
        except ValueError as error:
            raise ToolError(prompts.render('tools.web_read.undelivered', detail=error)) from error
        output = WebReadOutput(
            source_url=captured.url, provider=captured.provider, source_text=source_text,
        )
        return tool_response(tool_success(output.model_dump(mode="json")))

    web_read.extras = {**(web_read.extras or {}), "result_contract": WEB_READ_RESULT}
    return web_read
