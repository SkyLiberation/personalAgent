"""Encode existing model history for the target Chat Completions request."""

from copy import deepcopy
import re
from typing import Any

from personal_agent.capabilities.contracts.model import (
    MODEL_ACTION_NAME_PATTERN,
    ModelHistoryRefused,
    ModelRuntimeFeedback,
    ModelToolExchange,
)
from personal_agent.kernel.prompt_registry import PromptCatalog


def encode_tool_exchange(
    exchange: ModelToolExchange,
    *,
    provider_host: str,
    model: str,
    operation: str,
    permit_native: bool = True,
) -> list[dict[str, Any]]:
    def refused(detail: str) -> ModelHistoryRefused:
        return ModelHistoryRefused(operation, detail, before_message_index=exchange.before_message_index)

    assistant = exchange.assistant
    payload = assistant.payload
    if payload.get("role") != "assistant":
        raise refused("助手消息角色无效。")
    calls = payload.get("tool_calls")
    if calls is None:
        calls = []
    if not isinstance(calls, list):
        raise refused("工具调用列表无效。")
    call_ids = []
    for index, call in enumerate(calls, 1):
        call_id = call.get("id") if isinstance(call, dict) else None
        if not isinstance(call_id, str) or not call_id or "\x00" in call_id:
            raise refused(f"第 {index} 个工具调用缺少合法 ID。")
        call_ids.append(call_id)
    if len(set(call_ids)) != len(call_ids):
        raise refused("工具调用 ID 重复。")
    if call_ids != [result.call_id for result in exchange.results]:
        raise refused("工具调用和真实结果或拒绝回执未按原顺序配对。")
    if any(not isinstance(result.content, str) for result in exchange.results):
        raise refused("工具回执缺少可表达的原文。")

    messages: list[dict[str, Any]] = []
    if permit_native and (assistant.provider_host, assistant.model) == (provider_host, model):
        messages.append(deepcopy(payload))
    else:
        content = payload.get("content")
        if content is not None and not isinstance(content, str):
            raise refused("助手正文不是可移植的普通文本。")
        if payload.get("function_call") is not None or payload.get("audio") is not None:
            raise refused("助手历史包含无法移植的旧式调用或音频。")
        if not calls and content is None and payload.get("refusal") is not None:
            raise refused("助手拒绝缺少可移植的普通文本。")
        portable_calls = []
        for index, (call_id, call) in enumerate(zip(call_ids, calls, strict=True), 1):
            function = call.get("function")
            if call.get("type") != "function" or not isinstance(function, dict):
                raise refused(f"第 {index} 个工具调用无法用目标函数协议表达。")
            name, arguments = function.get("name"), function.get("arguments")
            if not isinstance(name, str) or re.fullmatch(MODEL_ACTION_NAME_PATTERN, name) is None:
                raise refused(f"第 {index} 个工具调用缺少合法名称。")
            if not isinstance(arguments, str):
                raise refused(f"第 {index} 个工具调用缺少原始参数字符串。")
            portable_calls.append({"id": call_id, "type": "function",
                                   "function": {"name": name, "arguments": arguments}})
        if portable_calls or content is not None:
            message = {"role": "assistant", "content": content}
            if portable_calls:
                message["tool_calls"] = portable_calls
            messages.append(message)
    messages.extend({"role": "tool", "tool_call_id": result.call_id, "content": result.content}
                    for result in exchange.results)
    messages.extend({"role": "system", "content": content} for content in exchange.runtime_feedback)
    return messages


def encode_runtime_feedback(feedback: ModelRuntimeFeedback, *, prompts: PromptCatalog) -> dict[str, str]:
    content = feedback.feedback
    if (output := feedback.rejected_output) is not None and (public := output.public_json()):
        content += "\n\n" + prompts.render("conversation.rejected_output_excerpt", excerpt=public)
    return {"role": "system", "content": content}
