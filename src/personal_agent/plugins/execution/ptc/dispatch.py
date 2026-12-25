"""A program calls only the operations it was shown. The host owns every effect."""

from dataclasses import dataclass, field
from time import perf_counter
from uuid import uuid4

from pydantic import JsonValue

from personal_agent.application.conversation.answer_results import DirectAnswerResult
from personal_agent.application.conversation.mcp_records import begin_mcp_write_dispatch
from personal_agent.application.conversation.model_actions import decode_model_action_invocations
from personal_agent.application.conversation.models import (
    ActionObservation, AnswerResultInvocation, DecisionFeedback, FinalMessage, MCPWriteDispatch,
)
from personal_agent.capabilities.contracts.model import ModelActionInvocation, StructuredOutputFailure
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.plugins.core.tools.control_tools import ControlToolCall
from personal_agent.plugins.core.tools.session_tools import ProgramHost
from personal_agent.plugins.core.tools.step import ToolStep, ToolStepCall

from .audit import DispatchJournal, DispatchResult, DispatchStart, DispatchStatus, ProgramIdentity
from .runtime import ProgramError, ToolReply


@dataclass(slots=True)
class ProgramDispatch:
    root: ToolStepCall
    step: ToolStep
    execution: ProgramHost
    answer: DirectAnswerResult
    journal: DispatchJournal
    program: ProgramIdentity = field(init=False)
    handoff: ActionObservation | ControlToolCall | FinalMessage | None = None
    writes: int = 0
    calls: int = 0
    failures: int = 0
    unknown: bool = False
    digest: str = field(init=False)

    def __post_init__(self) -> None:
        action = self.root.action
        scope = self.root.scope
        self.program = ProgramIdentity(
            principal_digest=canonical_digest(scope.principal), session_id=scope.session_id, turn_id=scope.turn_id,
            invocation_id=self.root.origin.invocation_id, parent_call_id=action.action_id,
        )
        self.digest = canonical_digest({"tool_name": action.tool_name, "arguments": action.arguments})

    def was_started(self) -> bool:
        trace = self.execution.journal.get(self.root.scope.turn_id)
        root_id = self.root.action.action_id
        return (any(item.action_id == root_id for item in trace.mcp_write_dispatches)
                or any(item.origin.parent_call_id == root_id for item in (*trace.mcp_approvals, *trace.workspace_changes)))

    def _begin_write(self) -> None:
        action = self.root.action
        scope = self.root.scope
        self.program = ProgramIdentity(
            principal_digest=canonical_digest(scope.principal), session_id=scope.session_id, turn_id=scope.turn_id,
            invocation_id=self.root.origin.invocation_id, parent_call_id=action.action_id,
        )
        if not self.writes and not begin_mcp_write_dispatch(
            self.execution.journal, self.root.scope,
            MCPWriteDispatch(action_id=action.action_id, origin=self.root.origin, tool_name=action.tool_name,
                             request_digest=self.digest, binding=action.binding),
        ):
            self.unknown = True
            raise ProgramError("This program may already have produced effects. Verify before continuing.")
        self.writes += 1
        self.unknown = True

    def _reject(self, message: str) -> tuple[DispatchStatus, ToolReply]:
        self.failures += 1
        return "rejected", ToolReply(error=message)

    def __call__(self, name: str, args: dict[str, JsonValue], deadline: float) -> ToolReply:
        sub_id = f"ptc_{uuid4().hex}"
        start = DispatchStart(program=self.program, sub_call_id=sub_id, name=name, arguments=args)
        self.journal.append(self.program, start)
        try:
            status, reply = self._invoke(start, deadline)
        except BaseException:
            self.journal.append(self.program, DispatchResult(
                sub_call_id=sub_id, status="unknown" if self.unknown else "interrupted",
            ))
            raise
        data = reply.value
        receipt = data if status == "succeeded" and isinstance(data, dict) and data.get("status") == "accepted" else None
        self.journal.append(self.program, DispatchResult(sub_call_id=sub_id, status=status, receipt=receipt))
        return reply

    def _invoke(self, start: DispatchStart, deadline: float) -> tuple[DispatchStatus, ToolReply]:
        name = start.name
        if self.handoff is not None or self.unknown or name not in self.step.by_name:
            return self._reject("Unavailable subcall or unsettled write")
        if perf_counter() >= deadline:
            raise ProgramError("PTC timeout")
        root_id = self.root.action.action_id
        definition = self.step.by_name[name]
        terminal = self.step.returns_to_host(definition)
        trace = self.execution.journal.get(self.root.scope.turn_id)
        if trace.final_message is not None:
            raise ProgramError("Turn closed")
        if terminal:
            record = trace.require_tool_decision(self.root.origin, root_id)
            if self.calls or len(record.assistant.call_ids) != 1:
                return self._reject("Submit this operation alone in a separate run_code call")
        # Only host dispositions are recorded against the provider's own call.
        host_call = definition.control is not None or definition.kind == "answer_result"
        invocation = ModelActionInvocation(
            call_id=root_id if host_call else start.sub_call_id, name=name, arguments=start.arguments,
        )
        try:
            decoded = decode_model_action_invocations((invocation,), self.step)
        except StructuredOutputFailure as exc:
            return self._reject(str(exc))
        if isinstance(decoded, AnswerResultInvocation):
            self.handoff = self.answer.decode_operation(decoded)
            return "handoff", ToolReply()
        action = decoded.calls[0]
        if isinstance(action, DecisionFeedback):
            return self._reject(action.message)
        if isinstance(action, ControlToolCall):
            self.handoff = action
            return "handoff", ToolReply()
        origin = self.root.origin.model_copy(update={"parent_call_id": root_id})
        call = ToolStepCall.bind(action, trace, origin)
        self.calls += 1
        result = self.execution.invoke_binding(call, deadline=deadline, before_write=self._begin_write)
        if isinstance(result, DecisionFeedback):
            if result.reason_code == "approval_cancelled":
                raise ProgramError(result.message)
            return self._reject(f"{result.reason_code}: {result.message}")
        payload = result.payload
        self.unknown = result.status == "unknown" or payload.get("dispatch_settled") is False
        if payload.get("ok") is not True:
            self.failures += 1
            error = str(payload.get("error") or payload.get("error_kind") or "Tool failed")
            return ("unknown" if self.unknown else "failed"), ToolReply(error=error)
        if terminal:
            self.handoff = result.model_copy(update={
                "action_id": root_id, "execution_request_digest": self.digest,
            })
        return ("unknown" if self.unknown else "succeeded"), ToolReply(value=payload.get("data"))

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
