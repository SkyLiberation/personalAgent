"""Bind workspace read and edit tools to scoped filesystem operations."""

from collections.abc import Callable
from dataclasses import asdict
import logging
from typing import TypeVar

from pydantic import BaseModel

from personal_agent.application.text_edit import LiteralTextEdit
from personal_agent.application.workspace.files import (
    WORKSPACE_EDIT,
    WORKSPACE_READ,
    WorkspaceDirectory,
    WorkspaceEditCommand,
    WorkspaceEditReceipt,
    WorkspaceEditResult,
    WorkspaceFileError,
    WorkspaceFiles,
    WorkspaceFileTarget,
    WorkspaceReadResult,
)
from personal_agent.application.workspace.sandbox import EffectiveSandboxPolicy, WorkspacePolicies
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ToolArtifact, ToolBindingIdentity, ToolDefinition, ToolGovernance
from personal_agent.kernel.contracts.tool_result import model_result_contract
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.prompt_registry import PromptCatalog

from .workspace_records import WorkspaceEditExecutionRecords
from .file_reading import ReadFileArguments
from .records import AcceptedWorkspaceEditToolRequest
from .models import EffectiveToolCapability, InteractionTrace
from .ports import ConversationRevisionStore
from personal_agent.plugins.core.tools.step import ToolStepHandler


logger = logging.getLogger(__name__)
_Arguments = TypeVar("_Arguments", bound=BaseModel)
_Result = TypeVar("_Result", bound=BaseModel)


class WorkspaceFileContribution:
    def __init__(
        self, *, files: WorkspaceFiles, policies: WorkspacePolicies, journal: ConversationRevisionStore,
        directory: Callable[[InteractionTrace, EffectiveSandboxPolicy, WorkspaceFileTarget], WorkspaceDirectory],
        prompts: PromptCatalog, before_edit: Callable[[ExecutionScope], None] | None = None,
    ) -> None:
        self._files = files
        self.policies = policies
        self._journal = journal
        self._prompts = prompts
        self._directory = directory
        self._before_edit = before_edit
        self.records = WorkspaceEditExecutionRecords(journal)
        self.definitions = (
            _definition(WORKSPACE_READ, ReadFileArguments, WorkspaceReadResult, self._read,
                        description=prompts.get("conversation.read_file.description").template, write=False),
            _definition(WORKSPACE_EDIT, LiteralTextEdit, WorkspaceEditResult, self._edit,
                        description=prompts.get("artifact.edit_action.workspace_guard").template, write=True),
        )

    @property
    def handler(self) -> ToolStepHandler:
        return ToolStepHandler(
            "workspace_files.v1", tool_names=frozenset((WORKSPACE_READ, WORKSPACE_EDIT)), project=self._project,
        )

    def _project(
        self, tool: EffectiveToolCapability, trace: InteractionTrace, _source_platform: str,
    ) -> EffectiveToolCapability | None:
        scope = ExecutionScope(principal=trace.principal, session_id=trace.session_id, turn_id=trace.turn_id)
        try:
            policy = self.policies.resolve(scope)
        except PermissionError:
            return None
        roots = tuple(
            root.logical_root + "/" for root in policy.roots
            if root.purpose != "inputs" and root.identity != "command-local"
            and (tool.read_only or self.policies.exact_edit_allowed(scope, root))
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
            return self._prompts.render("conversation.read.start_line_out_of_bounds", total_lines=error.total_lines)
        if error.code == "start_column":
            return self._prompts.render("conversation.read.start_column_out_of_bounds")
        return self._prompts.render(f"workspace.file.{error.code}")

    def _read(self, arguments: ReadFileArguments, context: ToolGatewayContext) -> ToolArtifact:
        scope = context.execution_scope
        try:
            policy = self.policies.resolve(scope)
            target = WorkspaceFileTarget.resolve(arguments.file_path, policy, write=False)
            with self.policies.dispatch(scope, policy):
                directory = self._directory(self._trace(scope), policy, target)
                result = self._files.read(directory, target, scope=scope, call_id=context.tool_call_id,
                                          **arguments.model_dump())
        except PermissionError:
            return ToolArtifact(ok=False, error=self._prompts.render("workspace.file.permission"), error_kind="permission")
        except BlockingIOError:
            return ToolArtifact(ok=False, error=self._prompts.render("workspace.file.busy"), error_kind="not_executed")
        except WorkspaceFileError as error:
            return ToolArtifact(ok=False, error=self._message(error), error_kind=error.kind)
        except UnicodeDecodeError:
            return ToolArtifact(ok=False, error=self._prompts.render("workspace.file.utf8"), error_kind="invalid_param")
        except ValueError as error:
            return ToolArtifact(ok=False, error=str(error), error_kind="invalid_param")
        return ToolArtifact(ok=True, data=result.model_dump(mode="json"))

    def _edit(self, arguments: LiteralTextEdit, context: ToolGatewayContext) -> ToolArtifact:
        scope = context.execution_scope
        try:
            trace = self._trace(scope)
            if context.accepted_request_digest is None:
                raise PermissionError("工作区编辑未通过工具准入。")
            accepted = self.records.accepted(trace, scope, context.accepted_request_digest)
            if accepted.arguments != arguments or accepted.origin != context.origin:
                raise PermissionError("工作区编辑与原始工具调用不同。")
            if accepted.receipt is not None:
                return _tool_receipt(accepted.receipt)
            with self.policies.dispatch(scope, accepted.sandbox_policy):
                return self._edit_under_policy(scope, context.accepted_request_digest)
        except PermissionError:
            return ToolArtifact(ok=False, error=self._prompts.render("workspace.file.permission"), error_kind="permission")
        except BlockingIOError:
            return ToolArtifact(ok=False, error=self._prompts.render("workspace.file.busy"), error_kind="not_executed")
        except WorkspaceFileError as error:
            return ToolArtifact(ok=False, error=self._message(error), error_kind=error.kind)
        except ValueError as error:
            return ToolArtifact(ok=False, error=str(error), error_kind="invalid_param")

    def _edit_under_policy(self, scope: ExecutionScope, request_digest: str) -> ToolArtifact:
        trace = self._trace(scope)
        accepted = self.records.accepted(trace, scope, request_digest)
        if settled := self.recover(accepted):
            return _tool_receipt(settled)
        if accepted.failure is not None:
            return ToolArtifact.model_validate(accepted.failure.payload)
        policy = accepted.sandbox_policy
        target = WorkspaceFileTarget.resolve(accepted.arguments.file_path, policy, write=True)
        directory = self._directory(trace, policy, target)
        command = WorkspaceEditCommand(
            scope=scope, request_digest=request_digest, policy=policy, target=target,
            expected_version=self._files.expected_version(target), edit=accepted.arguments,
        )
        if self._before_edit is not None:
            self._before_edit(scope)
        if not self.records.begin(command):
            current = self.records.accepted(self._trace(scope), scope, request_digest)
            if settled := self.recover(current):
                return _tool_receipt(settled)
            raise PermissionError("工作区编辑已被拒绝。")
        receipt = self._execute_edit(directory, command, accepted.action_id)
        try:
            self.records.settle(scope, receipt)
        except Exception:
            # A late journal failure cannot authorize a second physical edit.
            logger.exception("Could not confirm the workspace edit receipt for %s", command.digest)
            try:
                committed = self.records.accepted(self._trace(scope), scope, request_digest).receipt
            except Exception:
                logger.exception("Could not reload the workspace edit receipt for %s", command.digest)
                committed = None
            return _tool_receipt(committed if committed is not None else self._unknown_receipt(command))
        if receipt.result is not None:
            try:
                self._files.observe(target, receipt.result.content_digest)
            except Exception:
                logger.exception("Could not publish the observed workspace version for %s", command.digest)
        return _tool_receipt(receipt)

    def _execute_edit(self, directory: WorkspaceDirectory, command: WorkspaceEditCommand,
                      call_id: str) -> WorkspaceEditReceipt:
        try:
            result = self._files.edit(directory, command, call_id=call_id)
        except WorkspaceFileError as error:
            return WorkspaceEditReceipt(
                command_digest=command.digest, status="failed", error=self._message(error), error_kind=error.kind,
            )
        except UnicodeDecodeError:
            return WorkspaceEditReceipt(
                command_digest=command.digest, status="failed",
                error=self._prompts.render("workspace.file.utf8"), error_kind="invalid_param",
            )
        except ValueError as error:
            return WorkspaceEditReceipt(
                command_digest=command.digest, status="failed", error=str(error), error_kind="invalid_param",
            )
        except Exception:
            logger.exception("Could not confirm workspace edit %s", command.digest)
            return self._unknown_receipt(command)
        return WorkspaceEditReceipt(command_digest=command.digest, status="succeeded", result=result)

    def recover(self, accepted: AcceptedWorkspaceEditToolRequest) -> WorkspaceEditReceipt | None:
        if accepted.receipt is not None:
            return accepted.receipt
        if accepted.command is None:
            return None
        receipt = self._unknown_receipt(accepted.command)
        self.records.settle(accepted.execution_scope, receipt)
        return receipt

    def _unknown_receipt(self, command: WorkspaceEditCommand) -> WorkspaceEditReceipt:
        return WorkspaceEditReceipt(
            command_digest=command.digest, status="unknown",
            error=self._prompts.render("workspace.file.unknown"), error_kind="unknown",
        )


def _tool_receipt(receipt: WorkspaceEditReceipt) -> ToolArtifact:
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
    contract = model_result_contract(result.model_validate, definition_ref=f"{name}-result.v1")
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
