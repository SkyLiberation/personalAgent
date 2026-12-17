"""Validate the Bash authorization bound to a Conversation run."""

from datetime import UTC, datetime

from personal_agent.application.bash_execution.models import BashExecutionAuthorization

from .analysis_tasks import TaskHistorySource
from .deferred_results import parent_task
from .models import ChildToolPreview, ChildToolScope, DelegatedTurnSource, InteractionTrace
from .session_inbox import submitted_turn_id


def delegated_bash_allowed(
    scope: ChildToolScope, name: str, args: object, *,
    authorization: BashExecutionAuthorization, journal: TaskHistorySource,
) -> bool:
    source = scope.source
    if isinstance(source, ChildToolPreview):
        return name == "bash" and args is None and _eligible_parent(source, authorization, journal) is not None
    # Projection has no arguments. Dispatch rejects even false-like non-booleans before coercion.
    return (name == "bash" and (args is None or isinstance(args, dict) and args.get("run_in_background", False) is False)
            and delegated_bash_parent(source, authorization, journal) is not None)


def delegated_bash_parent(
    source: DelegatedTurnSource, authorization: BashExecutionAuthorization | None, journal: TaskHistorySource,
) -> InteractionTrace | None:
    parent = _eligible_parent(source, authorization, journal)
    if parent is not None and source in journal.child_activations(source.parent, active_only=True):
        return parent
    return None


def _eligible_parent(
    source: ChildToolPreview | DelegatedTurnSource, authorization: BashExecutionAuthorization | None, journal: TaskHistorySource,
) -> InteractionTrace | None:
    directory = authorization.workspace if authorization is not None else None
    if (directory is None or directory.mcp_server_id is not None or directory.single_writer
            or directory.access == "approval"):
        return None
    parent = journal.get(source.parent.turn_id)
    if (parent is None or parent_task(parent) != source.parent or parent.final_message is not None
            or isinstance(parent.input_source, DelegatedTurnSource) or not parent.agent_binding.tools.allows_bash
            or parent.execution_restrictions or parent.run_deadline_at is None
            or parent.run_deadline_at <= datetime.now(UTC) or parent.bash_authorization_digest is None):
        return None
    try:
        require_bash_authorization(parent, authorization, journal)
    except PermissionError:
        return None
    return parent


def require_bash_authorization(
    trace: InteractionTrace, authorization: BashExecutionAuthorization | None, journal: TaskHistorySource,
) -> BashExecutionAuthorization:
    origin_session = trace.session_id
    if isinstance(source := trace.input_source, DelegatedTurnSource):
        parent = journal.get(source.parent.turn_id)
        if (parent is None or parent_task(parent) != source.parent or source.parent.principal != trace.principal
                or parent.bash_authorization_digest != trace.bash_authorization_digest
                or source.child_session_id != trace.session_id
                or trace.turn_id != submitted_turn_id(trace.principal, trace.session_id, source.activation_id)
                or trace.run_deadline_at is None or parent.run_deadline_at is None
                or trace.run_deadline_at > parent.run_deadline_at):
            raise PermissionError("子轮次未绑定原父任务的 Bash 授权")
        origin_session = parent.session_id
    if (authorization is None or authorization.authorization_digest != trace.bash_authorization_digest
            or authorization.authorized_principal != trace.principal
            or authorization.conversation_id != origin_session
            or authorization.max_execution_seconds != trace.max_execution_seconds
            or trace.run_deadline_at is None):
        raise PermissionError("原Bash分析授权不可用或绑定已变化")
    return authorization
