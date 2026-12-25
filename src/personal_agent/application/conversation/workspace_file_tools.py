"""Bind workspace inspection and mutation tools to the current sandbox."""

from collections.abc import Callable
from dataclasses import asdict
import logging
from typing import TypeVar

from pydantic import BaseModel

from personal_agent.application.text_edit import LiteralTextEdit
from personal_agent.application.workspace.files import (
    WORKSPACE_EDIT,
    WORKSPACE_WRITE,
    WorkspaceMutationArguments,
    WorkspaceWriteResult,
    WriteFileArguments,
    WORKSPACE_READ,
    WORKSPACE_GREP,
    WorkspaceDirectory,
    WorkspaceMutationCommand,
    WorkspaceMutationReceipt,
    WorkspaceEditResult,
    WorkspaceFileError,
    WorkspaceFiles,
    WorkspaceFileTarget,
    WorkspaceReadCursor,
    WorkspaceReadResult,
    read_workspace_page,
)
from personal_agent.application.workspace.sandbox import EffectiveSandboxPolicy
from personal_agent.plugins.sandbox.sandbox_policy.policy import SandboxPolicyService
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ToolArtifact, ToolBindingIdentity, ToolDefinition, ToolGovernance
from personal_agent.kernel.contracts.tool_result import model_result_contract
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext

from .workspace_records import WorkspaceMutationRecords
from .file_reading import ReadFileArguments
from .file_search import FileSearchResult, GrepFileArguments, TextMatcher, search_workspace_text
from .task_files import task_root
from .records import AcceptedWorkspaceMutation
from .models import ChildToolScope, EffectiveToolCapability, InteractionTrace
from .ports import ConversationRevisionStore
from personal_agent.plugins.core.tools.admission import require_unrestricted_execution
from personal_agent.plugins.core.tools.step import ToolStepHandler
from personal_agent.application.conversation.file_reading import (
    READ_START_COLUMN_OUT_OF_BOUNDS_TEXT,
    READ_START_LINE_OUT_OF_BOUNDS_TEXT,
)

WORKSPACE_FILE_PERMISSION_TEXT = 'The current session permission or directory binding does not allow this file operation.'

FILE_ERRORS = {
    'exists': (
        'The target already exists. Read its current version if replacement is allowed, or choose a '
        'new filename.'
    ),
    'parent': 'A parent component is a file or link. Choose a real directory.',
    'write_failed': 'File write failed. Check directory permissions and free space.',
    'invalid_path': 'Use a complete workspace file path from the tool declaration.',
    'regular_file': 'Specify a regular text file in the workspace.',
    'unobserved': 'FS_NOT_OBSERVED: Read the file with tool_read_file, then submit the edit.',
    'stale': 'FS_STALE_VERSION: The file changed or disappeared. Read it again with tool_read_file before editing.',
    'platform': 'This environment cannot verify the workspace directory identity.',
    'directory': 'The workspace directory is unavailable.',
    'unreadable': 'The workspace file is unreadable.',
    'permission': WORKSPACE_FILE_PERMISSION_TEXT,
}

WORKSPACE_FILE_UNKNOWN_TEXT = (
    'The result of this workspace mutation could not be confirmed. Read the file and check its '
    'current content.'
)

WORKSPACE_FILE_BUSY_TEXT = 'The workspace is busy. Retry after the current operation finishes.'

WORKSPACE_FILE_UTF8_TEXT = 'Choose a UTF-8 text file.'


logger = logging.getLogger(__name__)
_Arguments = TypeVar("_Arguments", bound=BaseModel)
_Result = TypeVar("_Result", bound=BaseModel)


class WorkspaceFileContribution:
    def __init__(
        self, *, files: WorkspaceFiles, policies: SandboxPolicyService, journal: ConversationRevisionStore,
        directory: Callable[[InteractionTrace, EffectiveSandboxPolicy, WorkspaceFileTarget], WorkspaceDirectory],
        allow_child_write: bool, before_mutation: Callable[[ExecutionScope], None],
    ) -> None:
        self._files = files
        self.policies = policies
        self._journal = journal
        self._directory = directory
        self._before_mutation = before_mutation
        self._allow_child_write = allow_child_write
        self.records = WorkspaceMutationRecords(journal)
        self.read_edit_definitions = (
            _definition(WORKSPACE_READ, ReadFileArguments, WorkspaceReadResult, self._read,
                        description="Read a workspace text file.", write=False),
            _definition(WORKSPACE_EDIT, LiteralTextEdit, WorkspaceEditResult, self._mutate,
                        description="Edit a previously read workspace file.", write=True),
        )

        self.write_definition = _definition(
            WORKSPACE_WRITE, WriteFileArguments, WorkspaceWriteResult, self._mutate,
            description="Write a complete UTF-8 file. Missing parent directories are created automatically.", write=True,
        )

    @property
    def write_handler(self) -> ToolStepHandler:
        return ToolStepHandler("workspace_write.v1", tool_names=frozenset({WORKSPACE_WRITE}), project=self._project)

    @property
    def handler(self) -> ToolStepHandler:
        return ToolStepHandler(
            "workspace_files.v1", tool_names=frozenset((WORKSPACE_READ, WORKSPACE_EDIT)), project=self._project,
        )

    def search_definition(self, matcher: TextMatcher) -> ToolDefinition:
        def search(arguments: GrepFileArguments, context: ToolGatewayContext) -> ToolArtifact:
            return self._inspect(arguments.file_path, context, lambda content: search_workspace_text(
                content, arguments=arguments, matcher=matcher,
            ))

        return _definition(WORKSPACE_GREP, GrepFileArguments, FileSearchResult, search,
                           description="Search a workspace text file.", write=False)

    @property
    def search_handler(self) -> ToolStepHandler:
        return ToolStepHandler("workspace_search.v1", tool_names=frozenset({WORKSPACE_GREP}), project=self._project)

    def child_grant(self, child: ChildToolScope, name: str, _args: object) -> bool:
        if name not in {WORKSPACE_READ, WORKSPACE_GREP, WORKSPACE_WRITE}:
            return False
        parent = child.source.parent
        if name == WORKSPACE_WRITE:
            return self._allow_child_write and self.policies.can_delegate_create(parent.principal, parent.session_id)
        binding = self.policies.binding_for(parent.principal, parent.session_id)
        if binding is None:
            return False
        directory = binding.directory
        if directory is None:
            return binding.task_workspace
        return directory.supports_shared_access

    @staticmethod
    def _scope(trace: InteractionTrace) -> ExecutionScope:
        return ExecutionScope(principal=trace.principal, session_id=trace.session_id, turn_id=trace.turn_id)

    def _project(
        self, tool: EffectiveToolCapability, trace: InteractionTrace, _source_platform: str,
    ) -> EffectiveToolCapability | None:
        try:
            owner = task_root(trace, self._journal)
            scope = self._scope(owner)
            policy = self.policies.resolve(scope)
        except PermissionError:
            return None
        if tool.name == WORKSPACE_WRITE:
            if owner.turn_id != trace.turn_id and (
                not self._allow_child_write or not self.policies.can_delegate_create(owner.principal, owner.session_id)
            ):
                return None
            roots = tuple(root for root in policy.file_roots if root.can_create
                          and (owner.turn_id == trace.turn_id or root == policy.shared))
            if not roots:
                return None
            paths = tuple(root.logical_root + "/" for root in roots)
            replaceable = [root.logical_root + "/" for root in roots if root.can_replace]
            access = (f"Read before replacing an existing file. Replacement is allowed only under {', '.join(replaceable)}."
                      if replaceable else "Create only. Existing files cannot be overwritten.")
            return tool.model_copy(update={"file_roots": paths, "description": f"{tool.description} {access}"})
        roots = tuple(
            root.logical_root + "/" for root in policy.file_roots
            if tool.read_only or root.can_replace
        )
        return tool.model_copy(update={"file_roots": roots}) if roots else None

    def forget_workspace(self, identity: str) -> None:
        self._files.forget(identity)

    def _trace(self, scope: ExecutionScope) -> InteractionTrace:
        trace = self._journal.get(scope.turn_id) if scope.turn_id is not None else None
        if trace is None or (trace.principal, trace.session_id) != (scope.principal, scope.session_id):
            raise PermissionError("工作区工具需要当前会话的运行。")
        return trace

    def _message(self, error: WorkspaceFileError) -> str:
        if error.code == "start_line":
            return READ_START_LINE_OUT_OF_BOUNDS_TEXT.format(total_lines=error.total_lines)
        if error.code == "start_column":
            return READ_START_COLUMN_OUT_OF_BOUNDS_TEXT
        return FILE_ERRORS[error.code]

    def _read(self, arguments: ReadFileArguments, context: ToolGatewayContext) -> ToolArtifact:
        cursor = WorkspaceReadCursor(**arguments.model_dump())
        return self._inspect(arguments.file_path, context, lambda content: read_workspace_page(content, cursor))

    def _inspect(
        self, path: str, context: ToolGatewayContext,
        render: Callable[[bytes], WorkspaceReadResult | FileSearchResult],
    ) -> ToolArtifact:
        scope = context.execution_scope
        try:
            owner = task_root(self._trace(scope), self._journal)
            owner_scope = self._scope(owner)
            policy = self.policies.resolve(owner_scope)
            target = WorkspaceFileTarget.resolve(path, policy, write=False)
            with self.policies.dispatch(owner_scope, policy):
                directory = self._directory(owner, policy, target)
                content = self._files.snapshot(directory, target, scope=scope, call_id=context.tool_call_id)
            result = render(content)
            # A delegated read or search cannot satisfy the owner's edit precondition.
            if isinstance(result, WorkspaceReadResult) and scope.turn_id == owner.turn_id:
                self._files.observe(target, result.content_digest)
        except PermissionError:
            return ToolArtifact(ok=False, error=WORKSPACE_FILE_PERMISSION_TEXT, error_kind="permission")
        except BlockingIOError:
            return ToolArtifact(ok=False, error=WORKSPACE_FILE_BUSY_TEXT, error_kind="not_executed")
        except WorkspaceFileError as error:
            return ToolArtifact(ok=False, error=self._message(error), error_kind=error.kind)
        except UnicodeError:
            return ToolArtifact(ok=False, error=WORKSPACE_FILE_UTF8_TEXT, error_kind="invalid_param")
        except ValueError as error:
            return ToolArtifact(ok=False, error=str(error), error_kind="invalid_param")
        return ToolArtifact(ok=True, data=result.model_dump(mode="json"))

    def mutation_policy(self, scope: ExecutionScope) -> EffectiveSandboxPolicy:
        owner = task_root(self._trace(scope), self._journal)
        return self.policies.resolve(self._scope(owner))

    def _mutate(self, arguments: WorkspaceMutationArguments, context: ToolGatewayContext) -> ToolArtifact:
        scope = context.execution_scope
        try:
            trace = self._trace(scope)
            if context.accepted_request_digest is None:
                raise PermissionError("工作区写入未通过工具准入。")
            accepted = self.records.accepted(trace, scope, context.accepted_request_digest)
            if accepted.arguments != arguments or accepted.origin != context.origin:
                raise PermissionError("工作区写入与原始工具调用不同。")
            if accepted.receipt is not None:
                return _tool_receipt(accepted.receipt)
            owner = task_root(trace, self._journal)
            with self.policies.dispatch(self._scope(owner), accepted.sandbox_policy):
                return self._mutate_under_policy(scope, context.accepted_request_digest)
        except PermissionError:
            return ToolArtifact(ok=False, error=WORKSPACE_FILE_PERMISSION_TEXT, error_kind="permission")
        except BlockingIOError:
            return ToolArtifact(ok=False, error=WORKSPACE_FILE_BUSY_TEXT, error_kind="not_executed")
        except WorkspaceFileError as error:
            return ToolArtifact(ok=False, error=self._message(error), error_kind=error.kind)
        except ValueError as error:
            return ToolArtifact(ok=False, error=str(error), error_kind="invalid_param")

    def _mutate_under_policy(self, scope: ExecutionScope, request_digest: str) -> ToolArtifact:
        trace = self._trace(scope)
        accepted = self.records.accepted(trace, scope, request_digest)
        if settled := self.recover(accepted):
            return _tool_receipt(settled)
        if accepted.failure is not None:
            return ToolArtifact.model_validate(accepted.failure.payload)
        policy = accepted.sandbox_policy
        target = WorkspaceFileTarget.resolve(accepted.arguments.file_path, policy, write=True)
        owner = task_root(trace, self._journal)
        if owner.turn_id != trace.turn_id:
            require_unrestricted_execution(owner)
            shared = policy.shared
            if (not self._allow_child_write or not self.policies.can_delegate_create(owner.principal, owner.session_id)
                    or shared is None or shared.logical_root != target.logical_root):
                raise PermissionError("子会话只能在获准的共享目录新建文件")
        directory = self._directory(owner, policy, target)
        if not directory.can_create or (not directory.can_replace and isinstance(accepted.arguments, LiteralTextEdit)):
            raise PermissionError("工作区不允许此操作")
        expected = (self._files.expected_version(target, accepted.arguments)
                    if directory.can_replace and owner.turn_id == trace.turn_id else None)
        command = WorkspaceMutationCommand(
            scope=scope, request_digest=request_digest, policy=policy, target=target,
            expected_version=expected, arguments=accepted.arguments,
        )
        self._before_mutation(self._scope(owner))
        if not self.records.begin(command):
            current = self.records.accepted(self._trace(scope), scope, request_digest)
            if settled := self.recover(current):
                return _tool_receipt(settled)
            raise PermissionError("工作区写入已被拒绝。")
        receipt = self._execute_mutation(directory, command, accepted.action_id)
        try:
            self.records.settle(scope, receipt)
        except Exception:
            # A late journal failure cannot authorize a second physical edit.
            logger.exception("Could not confirm the workspace mutation receipt for %s", command.digest)
            try:
                committed = self.records.accepted(self._trace(scope), scope, request_digest).receipt
            except Exception:
                logger.exception("Could not reload the workspace mutation receipt for %s", command.digest)
                committed = None
            return _tool_receipt(committed if committed is not None else self._unknown_receipt(command))
        if receipt.result is not None and directory.can_replace and owner.turn_id == trace.turn_id:
            try:
                self._files.observe(target, receipt.result.content_digest)
            except Exception:
                logger.exception("Could not publish the observed workspace version for %s", command.digest)
        return _tool_receipt(receipt)

    def _execute_mutation(self, directory: WorkspaceDirectory, command: WorkspaceMutationCommand,
                      call_id: str) -> WorkspaceMutationReceipt:
        try:
            result = self._files.mutate(directory, command, call_id=call_id)
        except WorkspaceFileError as error:
            return WorkspaceMutationReceipt(
                command_digest=command.digest, status="failed", error=self._message(error), error_kind=error.kind,
            )
        except UnicodeError:
            return WorkspaceMutationReceipt(
                command_digest=command.digest, status="failed",
                error=WORKSPACE_FILE_UTF8_TEXT, error_kind="invalid_param",
            )
        except ValueError as error:
            return WorkspaceMutationReceipt(
                command_digest=command.digest, status="failed", error=str(error), error_kind="invalid_param",
            )
        except Exception:
            logger.exception("Could not confirm workspace mutation %s", command.digest)
            return self._unknown_receipt(command)
        return WorkspaceMutationReceipt(command_digest=command.digest, status="succeeded", result=result)

    def recover(self, accepted: AcceptedWorkspaceMutation) -> WorkspaceMutationReceipt | None:
        if accepted.receipt is not None:
            return accepted.receipt
        if accepted.command is None:
            return None
        receipt = self._unknown_receipt(accepted.command)
        self.records.settle(accepted.execution_scope, receipt)
        return receipt

    def _unknown_receipt(self, command: WorkspaceMutationCommand) -> WorkspaceMutationReceipt:
        return WorkspaceMutationReceipt(
            command_digest=command.digest, status="unknown",
            error=WORKSPACE_FILE_UNKNOWN_TEXT, error_kind="unknown",
        )


def _tool_receipt(receipt: WorkspaceMutationReceipt) -> ToolArtifact:
    if receipt.result is not None:
        return ToolArtifact(ok=True, data=receipt.result.model_dump(mode="json"))
    return ToolArtifact(ok=False, error=receipt.error, error_kind=receipt.error_kind)


def _definition(
    name: str, arguments: type[_Arguments], result: type[_Result],
    execute: Callable[[_Arguments, ToolGatewayContext], ToolArtifact], *, description: str, write: bool,
) -> ToolDefinition[_Arguments, _Result]:
    group = "files_and_artifacts"
    governance = ToolGovernance(
        business_effect="write" if write else "read", concurrency="exclusive" if write else "parallel",
        retry_safe=not write, side_effects=("write_local",) if write else ("read_local",),
        permission_scope="workspace:write" if write else "workspace:read", timeout_seconds=None,
    )
    schema = arguments.model_json_schema()
    contract = model_result_contract(result, definition_ref=f"{name}-result.v1")
    binding = ToolBindingIdentity(
        operation_id=name, branch_id="conversation",
        definition_digest=canonical_digest({
            "name": name, "description": description, "schema": schema, "group": group,
            "governance": asdict(governance), "result_contract": contract.definition_ref,
        }),
    )
    return ToolDefinition(
        name=name, description=description, input_schema=schema, governance=governance, binding=binding,
        validate_arguments=arguments.model_validate, execute=execute, group=group, conversation_only=True,
        result_contract=contract,
    )
