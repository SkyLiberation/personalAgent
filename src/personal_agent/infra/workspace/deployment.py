"""Load trusted workspace bindings and their optional Bash process permit."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, model_validator

from personal_agent.application.bash_execution.models import BashExecutionAuthorization, BashExecutionSettings
from personal_agent.application.workspace.sandbox import WorkspaceBinding


class WorkspaceDeployment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    bindings: tuple[WorkspaceBinding, ...] = ()
    bash: BashExecutionSettings | None = None

    @model_validator(mode="after")
    def validate_bindings(self) -> "WorkspaceDeployment":
        if len({item.id for item in self.bindings}) != len(self.bindings):
            raise ValueError("工作区部署绑定 ID 必须唯一")
        if len({(item.principal, item.session_id) for item in self.bindings}) != len(self.bindings):
            raise ValueError("一个会话只能有一个工作区部署绑定")
        approvals = [item for item in self.bindings if item.directory and item.directory.access == "approval"]
        if len(approvals) > 1:
            raise ValueError("一个 Runtime 只能装配一套独立的审批文件系统")
        self.bash_authorization()
        return self

    @property
    def approval_binding(self) -> WorkspaceBinding | None:
        return next((binding for binding in self.bindings
                     if binding.directory and binding.directory.access == "approval"), None)

    def bash_authorization(self) -> BashExecutionAuthorization | None:
        if self.bash is None:
            return None
        binding = next((item for item in self.bindings if item.id == self.bash.binding_id), None)
        if binding is None:
            raise ValueError("Bash 配置引用了不存在的工作区绑定")
        return BashExecutionAuthorization(binding=binding, **self.bash.model_dump())


def load_workspace_deployment(path: Path) -> WorkspaceDeployment:
    if path.is_symlink():
        raise ValueError("工作区部署配置不得为符号链接")
    return WorkspaceDeployment.model_validate_json(path.read_bytes())
