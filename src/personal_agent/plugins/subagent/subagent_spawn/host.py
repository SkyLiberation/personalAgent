"""Run one durable child activation through an isolated Conversation session."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from mimetypes import guess_type
from typing import Literal

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.errors import ConversationWriterBusy
from personal_agent.application.conversation.models import (
    DelegatedTurnSource,
    FinalMessage,
    InteractionTrace,
)
from personal_agent.application.conversation.resource_projection import (
    readable_resource_refs,
)
from personal_agent.application.conversation.session_inbox import submitted_turn_id
from personal_agent.kernel.contracts.answer_result import ConversationAnswerSegment
from personal_agent.kernel.contracts.background import DeferredOutput, ParentTaskBinding
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.orchestration.deferred_tool_access import DeferredToolAccess, specialize_child
from personal_agent.orchestration.deferred_workspace import DeferredWorkspace
from personal_agent.plugins.core.agent.plugin import Agents, ChildRequest
from personal_agent.plugins.core.session_data.journal import SessionData
from personal_agent.plugins.core.session_store.store import SessionStore
from personal_agent.plugins.subagent.subagent.contracts import (
    ActivationResult,
    ChildActivation,
)

logger = logging.getLogger(__name__)


class _ChildLeaseLost(RuntimeError):
    pass


class LocalChildAgent:
    def __init__(
        self,
        *,
        sessions: SessionStore,
        journal: SessionData,
        workspace: DeferredWorkspace,
        tool_access: DeferredToolAccess,
        artifacts: ArtifactService,
        agents: Agents,
        stopping: Callable[[ChildActivation], bool],
        authorized_parent: Callable[[ParentTaskBinding], InteractionTrace | None],
    ) -> None:
        self._journal = journal
        self._sessions = sessions
        self._tool_access = tool_access
        self._workspace = workspace
        self._artifacts = artifacts
        self._agents = agents
        self._stopping = stopping
        self._authorized_parent = authorized_parent

    def _checkpoint(self, activation: ChildActivation) -> InteractionTrace:
        parent = self._authorized_parent(activation.parent)
        if parent is None:
            raise PermissionError("The original parent task is no longer active")
        if self._stopping(activation):
            raise PermissionError("The child session has been closed")
        if datetime.now(UTC) >= activation.deadline:
            raise TimeoutError("The child activation reached its deadline")
        return parent

    def execute(self, activation: ChildActivation, current_lease: Callable[[], bool]) -> ActivationResult | None:
        principal = activation.parent.principal
        session_id = activation.child_ref
        turn_id = submitted_turn_id(principal, session_id, activation.id)

        def checkpoint() -> InteractionTrace:
            if not current_lease():
                raise _ChildLeaseLost
            parent = self._checkpoint(activation)
            required = set(activation.input_refs)
            for turn in self._journal.session_runs(principal=principal, session_id=session_id):
                required.update(turn.input_artifact_refs)
            if required and not required.issubset(readable_resource_refs(parent, self._journal)):
                raise PermissionError("The child task's input resources are no longer authorized")
            return parent

        def dispatch_parent() -> InteractionTrace | None:
            try:
                return checkpoint()
            except (PermissionError, TimeoutError, _ChildLeaseLost):
                return None

        try:
            checkpoint()
            source = DelegatedTurnSource(
                activation_id=activation.id, child_session_id=session_id, parent=activation.parent
            )
            if source not in self._journal.child_activations(activation.parent, active_only=True):
                raise PermissionError("子任务缺少有效的激活名额")
            preset = activation.session.agent_preset
            if preset is None:
                raise PermissionError("本地委派缺少预设绑定")
            role = activation.session.role
            request = ChildRequest(
                parent=activation.parent,
                bind_access=partial(self._tool_access.child_access, activation, checkpoint),
                specialize=partial(specialize_child, role=role) if role is not None else None,
                checkpoint=checkpoint,
            )
            with (
                self._agents.child(preset, request) as service,
                self._tool_access.activate(activation, dispatch_parent),
            ):
                view = service.run_delegated_turn(
                    source,
                    source_platform=activation.source_platform,
                    task=activation.message + self._workspace.instructions(activation),
                    input_artifact_refs=activation.input_refs,
                    deadline=activation.deadline,
                )
                record = self._journal.get(turn_id)
                if not current_lease():
                    return None
                return self._settle(activation, record, view.message.content, view.disposition)
        except (ConversationWriterBusy, _ChildLeaseLost):
            return None
        except TimeoutError:
            return self._stopped(activation, turn_id, "timed_out")
        except PermissionError:
            closed = self._stopping(activation) or self._authorized_parent(activation.parent) is None
            return self._stopped(activation, turn_id, "cancelled" if closed else "blocked")
        except Exception:
            logger.exception("Child Conversation %s failed", turn_id)
            return self._stopped(activation, turn_id, "failed")

    def cancel(self, activation: ChildActivation, status: Literal["cancelled", "timed_out"]) -> ActivationResult | None:
        turn_id = submitted_turn_id(activation.parent.principal, activation.child_ref, activation.id)
        return self._stopped(activation, turn_id, status)

    def _stopped(self, activation: ChildActivation, turn_id: str, status: str) -> ActivationResult | None:
        principal = activation.parent.principal
        try:
            with self._sessions.turn(principal, activation.child_ref, turn_id) as session:
                record = session.get(turn_id)
                if record is None:
                    return ActivationResult(status=status)
                if record.final_message is not None:
                    final = record.final_message
                    return self._settle(
                        activation,
                        record,
                        final.message,
                        status if final.disposition == "limitation" else final.disposition,
                    )
                message = {
                    "failed": "子任务执行失败。",
                    "blocked": "子任务的授权已变更。",
                    "timed_out": "子任务达到截止时间。",
                    "cancelled": "子任务已停止。",
                }[status]
                final = FinalMessage(
                    disposition="failed" if status == "failed" else "limitation",
                    segments=(ConversationAnswerSegment(text=message),),
                )
                self._journal.put(record.model_copy(update={"revision": record.revision + 1, "final_message": final}))
                return self._settle(activation, record, message, status)
        except ConversationWriterBusy:
            return None

    def _settle(
        self, activation: ChildActivation, trace: InteractionTrace, text: str, disposition: str
    ) -> ActivationResult:
        files = tuple(self._workspace.completed_files(activation, trace))
        scope = ExecutionScope(principal=trace.principal, session_id=trace.session_id, turn_id=trace.turn_id)
        outputs = []
        for path in files:
            (key,) = self._workspace.storage_keys((str(path),))
            slot = canonical_digest(key)
            resource = self._artifacts.publish_machine(
                execution_scope=scope,
                producer_key=f"local_child:{activation.id}:{slot}",
                producer_ref=activation.id,
                filename=path.name,
                content_type=guess_type(path.name)[0] or "application/octet-stream",
                file_bytes=path.read_bytes(),
                kind="child_result",
            )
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
        return ActivationResult(status=status, summary=text[:24_000], outputs=tuple(outputs))
