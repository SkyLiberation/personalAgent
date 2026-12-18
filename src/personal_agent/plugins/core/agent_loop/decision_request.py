"""Build the pure model-request projection for one Conversation decision step."""

from __future__ import annotations

import json

from pydantic import BaseModel

from personal_agent.application.conversation.analysis_tasks import (
    history_input_sources,
    task_message_indices,
)
from personal_agent.application.conversation.answer_results import DirectAnswerResult
from personal_agent.application.conversation.context_materialization import (
    materialize_interaction_inputs,
)
from personal_agent.application.conversation.history_models import (
    HistoryBlockBinding,
    HistoryNode,
    HistoryTurnPosition,
    InvocationHistoryBinding,
)
from personal_agent.application.conversation.interaction_projection import (
    project_interaction_inputs,
    render_interaction_input,
    user_turn_attachments,
)
from personal_agent.application.conversation.job_result_turns import JobResultTurns
from personal_agent.application.conversation.model_history import (
    LoopHistoryInput,
    LoopHistoryReader,
    latest_unpaired_rejected_output,
)
from personal_agent.application.conversation.models import (
    ArtifactSourceInput,
    EffectiveCapabilities,
    SubmittedFinal,
    TurnContextComposition,
)
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.application.conversation.resource_projection import (
    readable_resource_refs,
)
from personal_agent.application.conversation.task_context import task_turns
from personal_agent.application.conversation.todo_tools import todo_for_turn
from personal_agent.capabilities.contracts.model import (
    ModelRuntimeFeedback,
    ModelUserHistoryMessage,
    StructuredModelRequest,
    sealed_context_projection_ref,
)
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.plugins.core.agent.events import AgentEvents
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from personal_agent.plugins.core.session_data.model_invocations import (
    ConversationModelInvocations,
)
from personal_agent.plugins.core.system_prompt.assembly import PromptStep
from personal_agent.plugins.core.tools.session_tools import SessionTools

from .turn_policy import TurnPolicy


class DecisionRequestBuilder:
    """Own the read-only projection from committed turn facts to one decision step's model request."""

    def __init__(
        self,
        *,
        journal: ReadonlySessionData,
        resources: ResourcePolicy,
        tools: SessionTools,
        answer_result: DirectAnswerResult,
        prompts: PromptCatalog,
        model_invocations: ConversationModelInvocations,
        job_results: JobResultTurns | None,
        agent_events: AgentEvents,
        policy: TurnPolicy,
    ) -> None:
        self._journal = journal
        self._resources = resources
        self._tools = tools
        self._answer_result = answer_result
        self._prompts = prompts
        self._model_invocations = model_invocations
        self._job_results = job_results
        self._agent_events = agent_events
        self._policy = policy

    def build_decision_request(
        self,
        *,
        prompt: PromptStep,
        run_ref,
        messages,
        capabilities: EffectiveCapabilities,
        inputs,
        usage,
        turn_index,
        history_reader: LoopHistoryReader | None = None,
    ):
        """Build the same pure projection for candidate checks and actual model calls."""
        decision_trace = self._journal.get(run_ref)
        todo = todo_for_turn(decision_trace, self._journal)
        previous_turns = task_turns(self._journal, run_ref)
        message_indices = task_message_indices(decision_trace, previous_turns)
        sourced_inputs = history_input_sources(decision_trace, previous_turns, inputs)
        tool_calls_exhausted = not self._resources.tools_available(decision_trace, usage)
        wrapup = self._policy.check(decision_trace) == "wrapup"
        test_mode = self._answer_result.config.test_mode
        tool_step = self._tools.capture(decision_trace, capabilities, self._answer_result, wrapup=wrapup)
        action_definitions = tool_step.definitions
        assembly = prompt.assemble(
            decision_trace, capabilities, action_definitions,
            test_mode=test_mode, wrapup=wrapup, exhausted=tool_calls_exhausted,
        )
        guidance_actions = assembly.guidance_actions
        prompt_version = assembly.rendered.version
        sources = (*previous_turns, decision_trace)
        attachments = user_turn_attachments(
            sources, readable_resource_refs(decision_trace, self._journal), actions=guidance_actions, prompts=self._prompts,
        ) if any(turn.input_artifact_refs for turn in sources) else {}
        if attachments:
            prompt_version += "+" + self._prompts.get("conversation.context.attachment.text").version
            prompt_version += "+" + self._prompts.get("conversation.context.attachment.metadata").version
        visible_messages = [{"role": "system", "content": assembly.rendered.content}]
        message_sources: list[HistoryNode | None] = [None]
        context_origins = ()
        if decision_trace.job_result is not None:
            origin = self._job_results.source(decision_trace)
            visible_messages.append(origin.messages[-1].model_dump(mode="json"))
            message_sources.append(HistoryNode(turn_id=origin.turn_id, kind="user"))
            context_origins = (HistoryTurnPosition(turn_id=origin.turn_id, revision=origin.revision),)
            prompt_version += "+" + self._prompts.get("conversation.job_result").version
        message_owners = (*((turn.turn_id, kind) for turn in previous_turns for kind in ("user", "answer")),
                          (run_ref, "user"))
        for index, (turn_id, kind) in zip(message_indices, message_owners, strict=True):
            message = messages[index].model_dump(mode="json")
            if index in attachments:
                message["content"] += "\n\n" + attachments[index]
            visible_messages.append(message)
            message_sources.append(HistoryNode(turn_id=turn_id, kind=kind))
        latest_submission = next((source for source, item in reversed(sourced_inputs)
                                  if isinstance(item, SubmittedFinal)), None)
        decision_inputs = tuple((source, item) for source, item in sourced_inputs
                                if not isinstance(item, SubmittedFinal) or source == latest_submission)
        rendered = project_interaction_inputs(materialize_interaction_inputs(
            (item for _, item in decision_inputs), actions=guidance_actions, prompts=self._prompts))
        visible_inputs = tuple(item.model_copy(update={"source": source}) for (source, _), item in
                               zip(decision_inputs, rendered, strict=True))
        reader = self._agent_events.read_history if history_reader is None else history_reader
        history = reader(LoopHistoryInput(decision_trace, previous_turns, visible_messages, visible_inputs,
            guidance_actions, todo, self._prompts, tuple(message_sources), feedback=self._agent_events.feedback,
            readers=tool_step.history_readers))
        visible_messages, model_history = history.messages, history.exchanges
        blocks = list(history.blocks)
        conversation_content = visible_messages[1:]
        for addition in history.prompt_additions:
            prompt_version += "+" + addition.version
            blocks.append(HistoryBlockBinding(section="messages", index=len(visible_messages), sources=(addition.source,)))
            visible_messages.append({"role": "system", "content": addition.content})
        unpaired = []
        rejected = latest_unpaired_rejected_output(decision_trace, history.unpaired,
                                                   self._model_invocations.model_response_records)
        for item in history.unpaired:
            if isinstance(item.observation, ArtifactSourceInput):
                continue
            node = item.source
            if node is not None:
                blocks.append(HistoryBlockBinding(section="model_history", index=len(model_history) + len(unpaired),
                                                  sources=(node,)))
            output = rejected[1] if rejected is not None and rejected[0] == node else None
            if output is not None and output.public_json():
                prompt_version += "+" + self._prompts.get("conversation.rejected_output_excerpt").version
            unpaired.append(ModelRuntimeFeedback(feedback=render_interaction_input(item, prompts=self._prompts),
                                                 rejected_output=output))
        model_history = (*model_history, *unpaired)
        step_messages, step_versions, layout = prompt.step_messages(
            assembly, decision_trace, todo=None if history.todo_visible else todo,
            history=self._journal, position=len(visible_messages), plan_review_visible=history.plan_review_visible,
        )
        prompt_version = "+".join((prompt_version, *step_versions))
        if step_messages:
            # End-position exchanges still precede the new step messages.
            step_position = len(visible_messages)
            model_history = tuple(
                exchange.model_copy(update={"before_message_index": step_position})
                if exchange.before_message_index is None else exchange
                for exchange in model_history
            )
            for message in step_messages:
                if message.source is not None:
                    blocks.append(HistoryBlockBinding(section="messages", index=len(visible_messages),
                                                      sources=(message.source,), role="source"))
                visible_messages.append({"role": message.role, "content": message.content})
        request = StructuredModelRequest(
            operation="agent_interaction_turn",
            consumer_key="conversation:decision",
            version=prompt_version,
            messages=visible_messages,
            model_history=model_history,
            output_type=BaseModel,
            context_projection_ref=sealed_context_projection_ref(
                purpose="agent_interaction_turn",
                messages=visible_messages,
                model_history=model_history,
            ),
            temperature=0,
            max_tokens=self._resources.output_limit(decision_trace, usage),
            kind="tool_calling",
            action_definitions=action_definitions,
            action_choice=None if action_definitions else "none",
            max_output_repairs=0,
            metadata={"component": "conversation_interaction_loop", "prompt_name": assembly.primary.name},
        )
        action_definition_chars = len(
            json.dumps(
                [item.model_dump(mode="json") for item in action_definitions],
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        composition = TurnContextComposition(
            turn_index=turn_index,
            capability_projection_chars=assembly.rendered.policy_chars,
            model_action_definition_chars=action_definition_chars,
            # By subtraction, so the two segments are disjoint by construction and
            # always sum to the prompt that was sent.
            system_prompt_other_chars=len(assembly.rendered.content) - assembly.rendered.policy_chars,
            conversation_messages_chars=sum(
                len(item["content"]) for item in conversation_content
            ),
            typed_inputs_chars=sum(len(addition.content) for addition in history.prompt_additions)
                              + sum(len(message.content) for message in step_messages),
            native_history_chars=sum(
                sum(map(len, exchange.context_before)) +
                (len(exchange.feedback) + (len(exchange.rejected_output.public_json()) if exchange.rejected_output else 0)
                 if isinstance(exchange, ModelRuntimeFeedback) else
                 len(exchange.user_text) if isinstance(exchange, ModelUserHistoryMessage) else
                 len(json.dumps(exchange.assistant.payload, ensure_ascii=False))
                 + sum(len(result.content) for result in exchange.results)
                 + sum(map(len, exchange.runtime_feedback)))
                for exchange in model_history),
            prompt_version=assembly.primary.version,
            input_tokens=None,
            todo_ref=todo.ref if todo is not None and not test_mode else None,
        )
        binding = InvocationHistoryBinding(
            prompt=layout,
            position=tuple(HistoryTurnPosition(turn_id=turn.turn_id, revision=turn.revision) for turn in sources),
            context_origins=context_origins, activation_digest=history.activation_digest, blocks=tuple(blocks),
        )
        return request, composition, sources, binding, history.candidate_prunes
