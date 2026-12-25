"""Mount a single program entry over the session's authorized model actions."""

from dataclasses import dataclass, replace

from pydantic import ValidationError

from personal_agent.application.conversation.answer_results import DirectAnswerResult
from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import ActionObservation, EffectiveToolCapability, FinalMessage
from personal_agent.governance.native_registry import native_registry
from personal_agent.governance.tool_registry import ToolRegistry
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.core.system_prompt.sections import PromptProvider, PromptSection, PromptVariable
from personal_agent.plugins.core.tools.control_tools import ControlToolCall
from personal_agent.plugins.core.tools.requests import project_tool_action, project_tool_branch
from personal_agent.plugins.core.tools.session_tools import ProgramHost, ProgramRegistry
from personal_agent.plugins.core.tools.step import ToolStep, ToolStepCall

from .audit import DispatchJournal
from .dispatch import ProgramDispatch
from .runtime import Program, ProgramError, ProgramRuntime, ProgramScope
from .instructions import PROGRAM_RULES, SDK
from .sdk import render_sdk
from personal_agent.application.conversation.mcp_records import MCP_WRITE_UNKNOWN_TEXT


@dataclass(frozen=True, slots=True)
class PtcRegistry:
    registry: ToolRegistry
    runtime: ProgramRuntime
    answer: DirectAnswerResult
    journal: DispatchJournal
    name = "run_code"
    key = "ptc.v2"

    def _binding(self, step: ToolStep) -> ToolBindingIdentity:
        return ToolBindingIdentity(
            operation_id=self.name, branch_id=self.key,
            definition_digest=canonical_digest([action.model_dump(mode="json") for action in step.definitions]),
        )

    def project(self, step: ToolStep) -> ToolStep:
        if not step.definitions:
            return step
        if self.name in step.by_name:
            raise ValueError("Duplicate program entry")
        tools = {entry.definition.name: entry.definition for entry in self.registry.entries()}
        branches = [b for action in step.definitions for b in action.tool_branches]
        entry = EffectiveToolCapability(
            name=self.name, wire_name=self.name, description=(
                'Submit an isolated TypeScript async function body in code and its purpose in description. Use '
                'the SDK in the system message. timeoutMs defaults to 120000, max 600000.'
            ),
            input_schema=Program.model_json_schema(), strict=False, handler_key=self.key, binding=self._binding(step),
            concurrency="exclusive", safely_retryable=False,
            read_only=all(b.read_only for b in branches), planning_safe=all(b.planning_safe for b in branches),
        )
        program = project_tool_action(entry, description=entry.description, branches=(project_tool_branch(entry),))
        provider = PromptProvider(sections=(
            PromptSection(PROGRAM_RULES, order=900),
            PromptSection(SDK, order=901, variables=(
                PromptVariable("sdk", render_sdk(step, tools)),
            )),
        ))
        return replace(step, definitions=(program,), guidance=step.definitions, tool_prompt=provider)

    def execute(self, call: ToolStepCall, execution: ProgramHost) -> ActionObservation | ControlToolCall | FinalMessage:
        session = execution.tools
        trace = execution.journal.get(call.scope.turn_id)
        capabilities = session.effective_capabilities(run_ref=call.scope.turn_id, source_platform=call.source_platform)
        step = session.declarations(trace, capabilities, self.answer)
        binding = self._binding(step)
        dispatch = ProgramDispatch(call, step, execution, self.answer, self.journal)
        try:
            if not step.definitions or binding != call.action.binding:
                raise ProgramError("Tool bindings changed. Use the current catalog.")
            if dispatch.was_started():
                dispatch.unknown = True
                raise ProgramError(MCP_WRITE_UNKNOWN_TEXT)
            program = Program.model_validate(call.action.arguments)
            scope = ProgramScope(call.scope.principal.principal_id, call.scope.session_id, call.scope.turn_id,
                                 binding.definition_digest)
            output = self.runtime.run(scope, program, tuple(step.by_name), dispatch)
            return dispatch.handoff or dispatch.observation(output)
        except (ProgramError, ValidationError, OSError, ConversationOperationConflict) as exc:
            return dispatch.observation("", error=str(exc)[:4096])


def programs(registry: ToolRegistry, runtime: ProgramRuntime, answer: DirectAnswerResult, settings: Settings) -> ProgramRegistry:
    return PtcRegistry(registry, runtime, answer, DispatchJournal(settings.data_dir / "ptc_dispatches"))


PLUGIN = Plugin(services=(native_registry, programs))
