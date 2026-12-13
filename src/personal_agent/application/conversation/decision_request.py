"""Build the pure model-request projection for one Conversation decision step."""

from __future__ import annotations

import json
from collections.abc import Callable

from pydantic import BaseModel

from personal_agent.capabilities.contracts.model import (
    ModelRuntimeFeedback,
    ModelUserHistoryMessage,
    StructuredModelRequest,
    sealed_context_projection_ref,
)
from personal_agent.kernel.prompt_registry import PromptCatalog

from .analysis_tasks import history_input_sources, task_message_indices
from .answer_results import DirectAnswerResult
from .budget import ConversationBudget
from .context_materialization import materialize_interaction_inputs
from .deferred_results import parent_task
from .deferred_runtime import DeferredConversation
from .history_models import (
    HistoryBlockBinding,
    HistoryNode,
    HistoryTurnPosition,
    InvocationHistoryBinding,
)
from .interaction_projection import (
    project_interaction_inputs,
    render_interaction_input,
    user_turn_attachments,
)
from .interaction_prompt import build_interaction_system_prompt
from .job_result_turns import JobResultTurns
from .journal import InMemoryInteractionJournal
from .agent_events import AgentEvents
from .model_history import (
    LoopHistoryInput,
    LoopHistoryReader,
    latest_unpaired_rejected_output,
)
from .model_invocations import ConversationModelInvocations
from .models import (
    ArtifactSourceInput,
    CommittedUsage,
    InteractionTrace,
    SubmittedFinal,
    TurnContextComposition,
)
from .plan_mode import direct_user_task
from .resource_projection import readable_resource_refs
from .session_goal import SessionGoalService
from .session_tools import SessionTools
from .todo_tools import render_todo_recovery, todo_history_node


class DecisionRequestBuilder:
    """Own the read-only projection from committed turn facts to one decision step's model request."""

    def __init__(
        self,
        *,
        journal: InMemoryInteractionJournal,
        budget: ConversationBudget,
        tools: SessionTools,
        answer_result: DirectAnswerResult,
        prompts: PromptCatalog,
        model_invocations: ConversationModelInvocations,
        deferred: DeferredConversation | None,
        job_results: JobResultTurns | None,
        session_goals: SessionGoalService | None,
        runtime_checkpoint: Callable[[InteractionTrace], None] | None,
        task_turns: Callable[[str], tuple[InteractionTrace, ...]],
        agent_events: AgentEvents,
    ) -> None:
        self._journal = journal
        self._budget = budget
        self._tools = tools
        self._answer_result = answer_result
        self._prompts = prompts
        self._model_invocations = model_invocations
        self._deferred = deferred
        self._job_results = job_results
        self._session_goals = session_goals
        self._runtime_checkpoint = runtime_checkpoint
        self._task_turns = task_turns
        self._agent_events = agent_events

    def _decision_output_budget(self, trace: InteractionTrace, usage: CommittedUsage) -> int:
        if self._runtime_checkpoint is not None or trace.job_result is not None:
            return max(1, min(32_768, self._budget.remaining_model_tokens(trace, usage)))
        if self._deferred is not None and (limits := self._journal.budget_limits(parent_task(trace))) is not None:
            charge = self._journal.budget_charge(parent_task(trace))
            return max(1, min(32_768, limits.max_total_tokens - usage.total_tokens - charge.tokens))
        return 32_768

    def build_decision_request(
        self,
        *,
        run_ref,
        messages,
        capabilities,
        inputs,
        usage,
        turn_index,
        todo,
        history_reader: LoopHistoryReader | None = None,
    ):
        """Build the same pure projection for candidate checks and actual model calls."""
        decision_trace = self._journal.get(run_ref)
        previous_turns = self._task_turns(run_ref)
        message_indices = task_message_indices(decision_trace, previous_turns)
        sourced_inputs = history_input_sources(decision_trace, previous_turns, inputs)
        tool_calls_exhausted = self._budget.tool_calls_exhausted(usage, decision_trace)
        wrapup = self._agent_events.goal(decision_trace) == "wrapup"
        test_mode = self._answer_result.config.test_mode
        tool_step = self._tools.capture(decision_trace, capabilities, self._answer_result,
                                        wrapup=wrapup, guidance_enabled=not tool_calls_exhausted)
        action_definitions = tool_step.definitions
        guidance_actions = () if tool_calls_exhausted else action_definitions
        capability_projection = tool_step.capability_policy(capabilities)
        prompt_name = "conversation.action"
        prompt_version = self._prompts.get(prompt_name).version
        system_content = build_interaction_system_prompt(
            capability_projection=capability_projection,
            explicit_research_entry=decision_trace.deployment_digest is not None,
            prompts=self._prompts,
        )
        task_prompt = self._prompts.get("conversation.analysis.direct_task")
        system_content += task_prompt.template
        prompt_version += "+" + task_prompt.version
        for policy, version in tool_step.system_guidance:
            system_content += "\n\n" + policy
            prompt_version += "+" + version
        if test_mode:
            note = self._prompts.get("conversation.test_mode")
            system_content += "\n\n" + note.template
            prompt_version += "+" + note.version
        sources = (*previous_turns, decision_trace)
        attachments = user_turn_attachments(
            sources, readable_resource_refs(decision_trace, self._journal), actions=guidance_actions, prompts=self._prompts,
        ) if any(turn.input_artifact_refs for turn in sources) else {}
        if attachments:
            prompt_version += "+" + self._prompts.get("conversation.context.attachment.text").version
            prompt_version += "+" + self._prompts.get("conversation.context.attachment.metadata").version
        visible_messages = [{"role": "system", "content": system_content}]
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
            guidance_actions, todo, self._prompts, tuple(message_sources), feedback=self._agent_events.feedback))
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
        runtime_notices: list[str] = []
        plan_source = None
        if wrapup:
            goal = self._session_goals.get(decision_trace.principal, decision_trace.session_id).goal
            if goal is not None and goal.id == decision_trace.goal_round.goal_id:
                spec = self._prompts.get("conversation.goal.wrapup")
                runtime_notices.append(spec.render(goal=goal.model_dump_json(by_alias=True)))
                prompt_version += "+" + spec.version
        if decision_trace.execution_restrictions:
            spec = self._prompts.get("conversation.execution_restriction.active")
            runtime_notices.append(spec.render(mode=", ".join(sorted(decision_trace.execution_restrictions))))
            prompt_version += "+" + spec.version
        plan_mode = decision_trace.plan_mode
        if plan_mode is not None and plan_mode.active:
            name = "conversation.plan_mode.active" if direct_user_task(decision_trace) and not test_mode else "conversation.plan_mode.no_channel"
            spec = self._prompts.get(name)
            runtime_notices.append(spec.template)
            prompt_version += "+" + spec.version
        if plan_mode is not None and plan_mode.reviews and not history.plan_review_visible:
            review = plan_mode.reviews[-1]
            decision = plan_mode.decisions[-1] if plan_mode.decisions else None
            current_decision = decision if decision is not None and decision.revision == review.revision else None
            plan_context = {"plan": review.model_dump(mode="json"),
                "decision": current_decision.model_dump(mode="json") if current_decision is not None else None}
            spec = self._prompts.get("conversation.plan_mode.review_context")
            runtime_notices.append(spec.render(review=json.dumps(plan_context, ensure_ascii=False)))
            prompt_version += "+" + spec.version
            plan_source = HistoryNode(turn_id=decision_trace.turn_id, kind="result", step_no=review.step_no,
                                      call_id=review.call_id)
        step_sections: list[str] = []
        todo_source = None
        if todo is not None and not history.todo_visible and not test_mode:
            step_sections.append(render_todo_recovery(todo, prompts=self._prompts))
            prompt_version += "+" + self._prompts.get("conversation.todo.recovery").version
            todo_source = todo_history_node(todo, decision_trace, self._journal)
        for content, versions in tool_step.guidance:
            if content:
                step_sections.append(content)
            for version in versions:
                prompt_version += "+" + version
        if tool_calls_exhausted:
            feedback = self._prompts.get("conversation.context.tool_calls_exhausted")
            step_sections.append(feedback.template)
            prompt_version += "+" + feedback.version
        step_context = "\n\n".join(step_sections)
        if step_context or runtime_notices:
            # End-position exchanges still precede the new step message.
            step_position = len(visible_messages)
            model_history = tuple(
                exchange.model_copy(update={"before_message_index": step_position})
                if exchange.before_message_index is None else exchange
                for exchange in model_history
            )
            if step_context:
                if todo_source is not None:
                    blocks.append(HistoryBlockBinding(section="messages", index=len(visible_messages),
                                                      sources=(todo_source,), role="source"))
                visible_messages.append({"role": "user", "content": step_context})
            if runtime_notices:
                if plan_source is not None:
                    blocks.append(HistoryBlockBinding(section="messages", index=len(visible_messages),
                                                      sources=(plan_source,), role="source"))
                visible_messages.append({"role": "system", "content": "\n\n".join(runtime_notices)})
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
        max_tokens=self._decision_output_budget(decision_trace, usage),
        kind="tool_calling",
        action_definitions=action_definitions,
        max_output_repairs=0,
        metadata={"component": "conversation_interaction_loop", "prompt_name": prompt_name},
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
            capability_projection_chars=len(capability_projection),
            model_action_definition_chars=action_definition_chars,
            # By subtraction, so the two segments are disjoint by construction and
            # always sum to the prompt that was sent.
            system_prompt_other_chars=len(system_content) - len(capability_projection),
            conversation_messages_chars=sum(
                len(item["content"]) for item in conversation_content
            ),
            typed_inputs_chars=sum(len(addition.content) for addition in history.prompt_additions)
                              + len(step_context) + len("\n\n".join(runtime_notices)),
            native_history_chars=sum(
                sum(map(len, exchange.context_before)) +
                (len(exchange.feedback) + (len(exchange.rejected_output.public_json()) if exchange.rejected_output else 0)
                 if isinstance(exchange, ModelRuntimeFeedback) else
                 len(exchange.user_text) if isinstance(exchange, ModelUserHistoryMessage) else
                 len(json.dumps(exchange.assistant.payload, ensure_ascii=False))
                 + sum(len(result.content) for result in exchange.results)
                 + sum(map(len, exchange.runtime_feedback)))
                for exchange in model_history),
            prompt_version=self._prompts.get(prompt_name).version,
            input_tokens=None,
            todo_ref=todo.ref if todo is not None and not test_mode else None,
        )
        binding = InvocationHistoryBinding(
            position=tuple(HistoryTurnPosition(turn_id=turn.turn_id, revision=turn.revision) for turn in sources),
            context_origins=context_origins, activation_digest=history.activation_digest, blocks=tuple(blocks),
        )
        return request, composition, sources, binding, history.candidate_prunes
