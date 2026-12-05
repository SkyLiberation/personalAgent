"""Run one durable child activation through an isolated Conversation session."""

from collections.abc import Callable
from datetime import UTC, datetime
import logging
from mimetypes import guess_type
from typing import Literal

from personal_agent.kernel.contracts.answer_result import ConversationAnswerSegment
from personal_agent.application.conversation.errors import ConversationWriterBusy
from personal_agent.application.conversation.models import ConversationMessage, FinalMessage, InteractionTrace
from personal_agent.application.conversation.resource_projection import readable_resource_refs
from personal_agent.application.conversation.service import ConversationService
from personal_agent.application.conversation.session_inbox import submitted_turn_id
from personal_agent.application.delegation import ChildActivation, LocalAgentResult
from personal_agent.kernel.contracts.background import DeferredOutput, ParentTaskBinding
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope


logger = logging.getLogger(__name__)


class _ChildLeaseLost(RuntimeError):
    pass


class LocalChildAgent:
    def __init__(self, *, journal, workspace, artifacts, build_conversation: Callable,
                 is_closed: Callable[[str], bool], parent_closed: Callable[[ParentTaskBinding], bool]) -> None:
        self._journal = journal
        self._workspace = workspace
        self._artifacts = artifacts
        self._build_conversation = build_conversation
        self._is_closed = is_closed
        self._parent_closed = parent_closed

    def _checkpoint(self, activation: ChildActivation) -> InteractionTrace:
        parent = self._journal.get(activation.parent.turn_id)
        if parent is None or self._parent_closed(activation.parent):
            raise PermissionError("The original parent task is no longer active")
        if self._is_closed(activation.child_ref):
            raise PermissionError("The child session has been closed")
        if datetime.now(UTC) >= activation.deadline:
            raise TimeoutError("The child activation reached its deadline")
        return parent

    def execute(self, activation: ChildActivation, current_lease: Callable[[], bool]) -> LocalAgentResult | None:
        principal = activation.parent.principal
        session_id = activation.child_ref
        turn_id = submitted_turn_id(principal, session_id, activation.id)

        def checkpoint(_trace: InteractionTrace | None = None):
            if not current_lease():
                raise _ChildLeaseLost
            parent = self._checkpoint(activation)
            allowed = set(readable_resource_refs(parent, self._journal))
            inherited = {ref for turn in self._journal.session_runs(principal=principal, session_id=session_id)
                         for ref in turn.input_artifact_refs}
            if not set(activation.input_refs).union(inherited) <= allowed:
                raise PermissionError("The child task's input resources are no longer authorized")

        def can_dispatch() -> bool:
            try:
                checkpoint()
            except (PermissionError, TimeoutError, _ChildLeaseLost):
                return False
            return True

        try:
            checkpoint()
            service: ConversationService = self._build_conversation(activation, checkpoint)
            with self._workspace.activate(activation, can_dispatch):
                if self._journal.get(turn_id) is None:
                    new_session = self._journal.last_turn(principal=principal, session_id=session_id) is None
                    view = service.respond(session_id=session_id, principal=principal,
                        source_platform=activation.source_platform, client_request_id=activation.id,
                        message=ConversationMessage(role="user", content=activation.message + self._workspace.instructions(activation)),
                        input_artifact_refs=activation.input_refs, create_session=new_session)
                else:
                    view = service.respond(session_id=session_id, principal=principal,
                        source_platform=activation.source_platform, turn_id=turn_id)
                record = self._journal.get(turn_id)
                if not current_lease():
                    return None
                return self._settle(activation, record, view.message.content, view.disposition)
        except (ConversationWriterBusy, _ChildLeaseLost):
            return None
        except TimeoutError:
            return self._stopped(activation, turn_id, "timed_out")
        except PermissionError:
            closed = self._is_closed(session_id) or self._parent_closed(activation.parent)
            return self._stopped(activation, turn_id, "cancelled" if closed else "blocked")
        except Exception:
            logger.exception("Child Conversation %s failed", turn_id)
            return self._stopped(activation, turn_id, "failed")

    def cancel(self, activation: ChildActivation, status: Literal["cancelled", "timed_out"]) -> LocalAgentResult | None:
        turn_id = submitted_turn_id(activation.parent.principal, activation.child_ref, activation.id)
        return self._stopped(activation, turn_id, status)

    def _stopped(self, activation: ChildActivation, turn_id: str, status: str) -> LocalAgentResult | None:
        principal = activation.parent.principal
        try:
            with (self._journal.exclusive_session(principal=principal, session_id=activation.child_ref),
                  self._journal.exclusive_run(turn_id)):
                record = self._journal.get(turn_id)
                if record is None:
                    return LocalAgentResult(status=status)
                if record.final_message is not None:
                    final = record.final_message
                    return self._settle(activation, record, final.message,
                                        status if final.disposition == "limitation" else final.disposition)
                message = {"failed": "子任务执行失败。", "blocked": "子任务的授权已变更。",
                           "timed_out": "子任务达到截止时间。", "cancelled": "子任务已停止。"}[status]
                final = FinalMessage(disposition="failed" if status == "failed" else "limitation",
                                     segments=(ConversationAnswerSegment(text=message),))
                self._journal.put(record.model_copy(update={"revision": record.revision + 1, "final_message": final}))
                return self._settle(activation, record, message, status)
        except ConversationWriterBusy:
            return None

    def _settle(self, activation: ChildActivation, trace: InteractionTrace, text: str,
                disposition: str) -> LocalAgentResult:
        files = tuple(self._workspace.completed_files(activation, trace))
        scope = ExecutionScope(principal=trace.principal, session_id=trace.session_id, turn_id=trace.turn_id)
        outputs = []
        for path in files:
            (key,) = self._workspace.storage_keys((str(path),))
            slot = canonical_digest(key)
            resource = self._artifacts.publish_machine(execution_scope=scope,
                producer_key=f"local_child:{activation.id}:{slot}", producer_ref=activation.id, filename=path.name,
                content_type=guess_type(path.name)[0] or "application/octet-stream",
                file_bytes=path.read_bytes(), kind="child_result")
            outputs.append(DeferredOutput(slot=slot, ref=resource))
        missing_files = len(trace.messages) == 1 and len(files) != len(activation.output_paths)
        if disposition == "answer" and not missing_files:
            status = "succeeded"
        elif disposition in {"cancelled", "timed_out", "blocked"}:
            status = disposition
        else:
            status = "blocked" if disposition in {"plan_ready", "confirmation_required"} else "failed"
        if missing_files:
            text += "\n部分约定的输出文件未取得。"
        return LocalAgentResult(status=status, summary=text[:24_000], outputs=tuple(outputs),
                                tokens=trace.usage.total_tokens, steps=trace.usage.model_turns)
