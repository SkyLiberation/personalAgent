"""Typed identity, resource-ownership, and execution-association scopes."""

from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


TenantId = Annotated[str, Field(min_length=1, pattern=r"^[^:]+$")]
SessionId = Annotated[str, Field(min_length=1)]
TurnId = Annotated[str, Field(pattern=r"^(?:turn|irun)_[A-Za-z0-9_-]+$", max_length=128)]


def require_unqualified_user_id(value: str) -> str:
    """Keep bare user IDs disjoint from complete principal IDs in legacy stores."""
    if not value or ":" in value:
        raise ValueError("独立用户 ID 不能为空或包含冒号。")
    return value


UnqualifiedUserId = Annotated[str, AfterValidator(require_unqualified_user_id)]


class _ScopeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AuthenticatedPrincipal(_ScopeModel):
    tenant_id: TenantId
    user_id: str = Field(min_length=1)

    @property
    def principal_id(self) -> str:
        return f"{self.tenant_id}:{self.user_id}"


class ExecutionScope(_ScopeModel):
    """Bind execution to its authenticated Turn or standalone Run."""

    principal: AuthenticatedPrincipal
    session_id: SessionId | None = None
    turn_id: TurnId | None = None
    run_id: str | None = Field(default=None, min_length=1)
    project_id: str | None = None
    plan_version: int | None = Field(default=None, ge=1)
    logical_subgoal_id: str | None = None
    subgoal_version: int | None = Field(default=None, ge=1)
    task_id: str | None = None

    @model_validator(mode="after")
    def validate_binding(self) -> "ExecutionScope":
        if (self.turn_id is None) == (self.run_id is None):
            raise ValueError("execution scope must bind exactly one turn_id or run_id")
        if self.turn_id is not None and self.session_id is None:
            raise ValueError("turn_id requires session_id")
        project_fields = (
            self.plan_version,
            self.logical_subgoal_id,
            self.subgoal_version,
        )
        if any(value is not None for value in project_fields) and self.project_id is None:
            raise ValueError("plan/subgoal execution fields require project_id")
        if (self.logical_subgoal_id is None) != (self.subgoal_version is None):
            raise ValueError("logical_subgoal_id and subgoal_version must be provided together")
        return self


def standalone_execution_scope(
    *,
    tenant_id: str,
    user_id: str,
    run_id: str,
    task_id: str | None = None,
) -> ExecutionScope:
    """Materialize the execution scope of a standalone entry."""

    return ExecutionScope(
        principal=AuthenticatedPrincipal(tenant_id=tenant_id, user_id=user_id),
        run_id=run_id,
        task_id=task_id,
    )


__all__ = [
    "AuthenticatedPrincipal",
    "ExecutionScope",
    "SessionId",
    "TenantId",
    "TurnId",
    "standalone_execution_scope",
]
