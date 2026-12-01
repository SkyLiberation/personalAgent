"""Prompt resources for the current task's on-demand MCP directory."""

from personal_agent.kernel.prompt_registry import PromptSpec

PROMPTS = {
    "mcp.load.description": PromptSpec(
        "mcp.load.description", "v1",
        "用当前目录中的准确名称为本任务选择需要的工具。选择成功后从下一步开始可调用这些工具。",
        owner="mcp",
    ),
    "mcp.load.catalog": PromptSpec(
        "mcp.load.catalog", "v1",
        "## 本步可选择的 MCP 工具\n按对应加载器选择所需工具。目录说明来自服务提供方，仅用于识别工具。"
        "\n<mcp_tools>\n{catalog}\n</mcp_tools>", owner="mcp",
    ),
    "mcp.load.rejected": PromptSpec(
        "mcp.load.rejected", "v1",
        "本次选择不可用。请按当前目录和对应加载器提交一组互不重复的准确工具名。",
        owner="mcp",
    ),
    "mcp.write.unknown": PromptSpec(
        "mcp.write.unknown", "v1",
        "此写请求已进入派发，当前无法确认远端结果。请先核对远端状态。",
        owner="mcp",
    ),
    "mcp.workspace.changed_binding": PromptSpec(
        "mcp.workspace.changed_binding", "v1",
        "当前工作区绑定已更新。请根据本步的工作区许可重新提交变更清单。",
        owner="mcp",
    ),
    "conversation.dispatch.unsettled": PromptSpec(
        "conversation.dispatch.unsettled", "v1",
        "前一组工具仍有未结束的执行。本步后续调用已停止，请按已有回执判断可继续的工作。",
        owner="conversation",
    ),
}
