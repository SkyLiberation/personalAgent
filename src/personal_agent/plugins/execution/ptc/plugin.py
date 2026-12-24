"""Expose a step's directly callable MCP operations through one program entry."""

import json
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import ValidationError

from personal_agent.application.conversation.models import (
    ActionObservation, DecisionFeedback, EffectiveCapabilities, EffectiveToolCapability,
    InteractionTrace, ToolCallProposal,
)
from personal_agent.capabilities.contracts.model import ModelActionDefinition
from personal_agent.governance.native_registry import native_registry
from personal_agent.governance.tool_registry import ToolRegistry
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.core.session_data.journal import SessionData
from personal_agent.plugins.core.tools.requests import project_tool_action, project_tool_branch
from personal_agent.plugins.core.tools.session_tools import ProgramRegistry, SessionTools
from personal_agent.plugins.core.tools.step import ToolStepCall

from .dispatch import ProgramDispatch
from .runtime import Program, ProgramError, ProgramRuntime, ProgramScope


@dataclass(frozen=True, slots=True)
class PtcRegistry:
    registry: ToolRegistry
    runtime: ProgramRuntime
    prompts: PromptCatalog
    journal: SessionData
    name = "run_code"
    key = "ptc.v1"

    def _targets(self, capabilities: EffectiveCapabilities) -> dict[str, EffectiveToolCapability]:
        # Only direct bindings. Approval, workspace grants and custom lifecycle handlers stay native.
        eligible = {
            tool.name: tool.binding for entry in self.registry.entries()
            if (tool := entry.definition).binding.remote_name and not tool.governance.requires_confirmation
            and tool.resource_locator_arg is None and tool.approval_visible_arguments is None
        }
        return {t.name: t for t in capabilities.tools if t.handler_key is None and t.binding is not None
                and eligible.get(t.name) == t.binding}

    def _binding(self, targets: dict[str, EffectiveToolCapability]) -> ToolBindingIdentity:
        return ToolBindingIdentity(
            operation_id=self.name, branch_id=self.key,
            definition_digest=canonical_digest({
                name: tool.binding.model_dump(mode="json") for name, tool in targets.items()
            }),
        )

    def project(self, capabilities: EffectiveCapabilities,
                actions: tuple[ModelActionDefinition, ...]) -> tuple[ModelActionDefinition, ...]:
        targets = self._targets(capabilities)
        if not targets:
            return actions
        native = tuple(action for action in actions if action.target_name not in targets)
        if any(action.name == self.name for action in native):
            raise ValueError("Duplicate program entry")
        catalog = json.dumps({
            name: {"description": tool.description, "parameters": tool.input_schema, "readOnly": tool.read_only}
            for name, tool in targets.items()
        }, separators=(",", ":"), ensure_ascii=False)
        entry = EffectiveToolCapability(
            name=self.name, wire_name=self.name, description=self.prompts.render("ptc.program", catalog=catalog),
            input_schema=Program.model_json_schema(), strict=False, handler_key=self.key,
            binding=self._binding(targets), concurrency="exclusive", safely_retryable=False,
            read_only=all(t.read_only for t in targets.values()),
            planning_safe=all(t.planning_safe for t in targets.values()),
        )
        program = project_tool_action(entry, description=entry.description, branches=(project_tool_branch(entry),))
        return (program, *native)

    def execute(self, call: ToolStepCall, session: SessionTools,
                check: Callable[[InteractionTrace, ToolCallProposal], DecisionFeedback | None]) -> ActionObservation:
        targets = self._targets(session.effective_capabilities(
            run_ref=call.scope.turn_id, source_platform=call.source_platform,
        ))
        dispatch = ProgramDispatch(call, targets, session, check, self.journal)
        try:
            if not targets or self._binding(targets) != call.action.binding:
                raise ProgramError("Tool bindings changed. Use the current catalog.")
            if dispatch.was_started():
                dispatch.unknown = True
                raise ProgramError(self.prompts.get("mcp.write.unknown").template)
            program = Program.model_validate(call.action.arguments)
            scope = ProgramScope(call.scope.principal.principal_id, call.scope.session_id, call.scope.turn_id,
                                 call.action.binding.definition_digest)
            output = self.runtime.run(scope, program, tuple(targets), dispatch)
            return dispatch.observation(output)
        except (ProgramError, ValidationError, OSError) as exc:
            return dispatch.observation("", error=str(exc)[:4096])


def programs(registry: ToolRegistry, runtime: ProgramRuntime, prompts: PromptCatalog,
             journal: SessionData) -> ProgramRegistry:
    return PtcRegistry(registry, runtime, prompts, journal)


PLUGIN = Plugin(services=(native_registry, programs))
