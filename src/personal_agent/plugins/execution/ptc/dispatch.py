"""One model program, independent gateway calls and a durable write barrier."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from uuid import uuid4

from pydantic import JsonValue

from personal_agent.application.conversation.mcp_records import begin_mcp_write_dispatch
from personal_agent.application.conversation.models import (
    ActionObservation, DecisionFeedback, EffectiveToolCapability, InteractionTrace,
    MCPWriteDispatch, ToolCallProposal,
)
from personal_agent.application.conversation.task_files import branch_resource_refs
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.plugins.core.session_data.journal import SessionData
from personal_agent.plugins.core.tools.session_tools import SessionTools
from personal_agent.plugins.core.tools.step import ToolStepCall

from .runtime import ProgramError, ToolReply


@dataclass(slots=True)
class ProgramDispatch:
    root: ToolStepCall
    targets: dict[str, EffectiveToolCapability]
    session: SessionTools
    check: Callable[[InteractionTrace, ToolCallProposal], DecisionFeedback | None]
    journal: SessionData
    writes: int = 0
    calls: int = 0
    failures: int = 0
    unknown: bool = False
    digest: str = field(init=False)

    def __post_init__(self) -> None:
        action = self.root.action
        self.digest = canonical_digest({"tool_name": action.tool_name, "arguments": action.arguments})

    def was_started(self) -> bool:
        trace = self.journal.get(self.root.scope.turn_id)
        return any(item.action_id == self.root.action.action_id for item in trace.mcp_write_dispatches)

    def _begin_write(self) -> None:
        action = self.root.action
        if not self.writes and not begin_mcp_write_dispatch(
            self.journal, self.root.scope,
            MCPWriteDispatch(action_id=action.action_id, origin=self.root.origin, tool_name=action.tool_name,
                             request_digest=self.digest, binding=action.binding),
        ):
            self.unknown = True
            raise ProgramError("This program may already have produced effects. Verify before continuing.")
        self.writes += 1
        self.unknown = True

    def _reject(self, message: str) -> ToolReply:
        self.failures += 1
        return ToolReply(error=message)

    def __call__(self, name: str, args: dict[str, JsonValue], deadline: float) -> ToolReply:
        target = self.targets.get(name)
        if not target or not target.binding or self.unknown:
            return self._reject("Unavailable subcall or unsettled write")
        trace = self.journal.get(self.root.scope.turn_id)
        action = ToolCallProposal(
            action_id=f"ptc_{uuid4().hex}", tool_name=name, binding=target.binding,
            arguments=args, read_only=target.read_only, planning_safe=target.planning_safe,
        )
        rejected = self.check(trace, action) or self.session.dispatch_feedback(trace, action)
        if rejected:
            return self._reject(rejected.message)
        origin = self.root.origin.model_copy(update={"parent_call_id": self.root.action.action_id})
        request = replace(ToolStepCall.bind(action, trace, origin).request(), deadline=deadline)
        validation = self.session.port.validate_interaction_call(request)
        if validation.status != "accepted":
            return self._reject(validation.message or validation.status)
        if not target.read_only:
            self._begin_write()
        self.calls += 1
        result = self.session.port.invoke_interaction(
            request, allowed_resource_refs=branch_resource_refs(trace, self.journal),
        )
        payload = result.payload
        self.unknown = not target.read_only and (
            payload.get("error_kind") == "unknown" or payload.get("dispatch_settled") is False
        )
        if payload.get("ok") is not True:
            return self._reject(str(payload.get("error") or payload.get("error_kind") or "Tool failed"))
        return ToolReply(value=payload["data"])

    def observation(self, output: str, *, error: str | None = None) -> ActionObservation:
        payload = {"ok": not error and not self.unknown, "data": {"text": output, "calls": self.calls,
                   "failed": self.failures, "writes_dispatched": self.writes}}
        if error:
            payload["error"] = error + " (completed writes are not rolled back)"
        if self.unknown:
            payload.update(error="Write outcome unknown. Verify remote state before proceeding.",
                           error_kind="unknown", dispatch_settled=False)
        return ActionObservation(
            kind="tool_result", action_id=self.root.action.action_id, capability_id=self.root.action.tool_name,
            status="unknown" if self.unknown else "failed" if error else "succeeded", payload=payload,
            evidence_eligible=False, execution_request_digest=self.digest,
        )
