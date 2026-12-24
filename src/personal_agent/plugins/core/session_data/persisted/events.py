"""One durable line per session transaction, including changes invisible to Web readers."""

from dataclasses import dataclass, field, replace
from itertools import chain
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.injected_context import (
    ContextDelivery,
    InjectedContext,
)
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.plan_mode import (
    PlanModeCommand,
    PlanModeSelection,
)
from personal_agent.application.conversation.session_goal import (
    GoalToolCall,
    SessionGoalView,
)
from personal_agent.application.conversation.session_inbox import SessionInput
from personal_agent.application.workspace.sandbox import SandboxSelection
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, TurnId
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.plugins.core.session_data.commits import (
    InputChange,
    Scope,
    SessionSandboxModeChanged,
    StoredCommit,
    scope_key,
)
from personal_agent.plugins.core.session_data.identity import SessionCreation
from personal_agent.plugins.core.session_data.storage import InteractionKind
from personal_agent.plugins.llm.llm.session_model import SavedSessionModel

from .revision import RevisionDelta, TurnHistory


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class InputEntry(_Record):
    item: SessionInput
    binding: AgentPreset
    change: InputChange


class Injection(_Record):
    fact: InjectedContext
    delivery: ContextDelivery


class PlanEntry(_Record):
    command: PlanModeCommand
    selection: PlanModeSelection


class GoalEntry(_Record):
    view: SessionGoalView
    operation: str
    call: GoalToolCall | None
    creation_command: str | None


class DeferredEntry(_Record):
    state: DeferredTurnState
    ready_at: float | None


class Frame(BaseModel):
    """Private draft until append. A public batch has a separate, gap-free cursor."""

    model_config = ConfigDict(extra="forbid")

    scope: Scope
    position: int = Field(ge=1)
    recorded_ns: int = Field(ge=1)
    creation: SessionCreation | None = None
    starts: list[InteractionTrace] = Field(default_factory=list)
    changes: dict[TurnId, RevisionDelta] = Field(default_factory=dict)
    inputs: list[InputEntry] = Field(default_factory=list)
    contexts: list[Injection] = Field(default_factory=list)
    plans: list[PlanEntry] = Field(default_factory=list)
    goals: list[GoalEntry] = Field(default_factory=list)
    model: SavedSessionModel | None = None
    deferred: dict[TurnId, DeferredEntry] = Field(default_factory=dict)
    interactions: dict[TurnId, InteractionKind | None] = Field(default_factory=dict)
    retries: dict[TurnId, float | None] = Field(default_factory=dict)
    commit: StoredCommit | None = None

    def empty(self) -> bool:
        return not any(
            (
                self.creation,
                self.starts,
                self.changes,
                self.inputs,
                self.contexts,
                self.plans,
                self.goals,
                self.model,
                self.deferred,
                self.interactions,
                self.retries,
                self.commit,
            )
        )


@dataclass(frozen=True, slots=True)
class SessionView:
    """Immutable published prefix. Unchanged histories and typed facts are shared by readers."""

    scope: Scope
    position: int = 0
    last_start_ns: int = 0
    creation: SessionCreation | None = None
    turns: dict[TurnId, TurnHistory] = field(default_factory=dict)
    inputs: dict[str, InputEntry] = field(default_factory=dict)
    contexts: dict[tuple[str, str], Injection] = field(default_factory=dict)
    plans: dict[str, PlanEntry] = field(default_factory=dict)
    goals: tuple[GoalEntry, ...] = ()
    model: SavedSessionModel = field(default_factory=SavedSessionModel)
    deferred: dict[TurnId, DeferredEntry] = field(default_factory=dict)
    interactions: dict[TurnId, InteractionKind] = field(default_factory=dict)
    retries: dict[TurnId, float] = field(default_factory=dict)
    commits: tuple[StoredCommit, ...] = ()
    sandbox: SandboxSelection | None = None

    @property
    def principal(self) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(tenant_id=self.scope[0], user_id=self.scope[1])

    @property
    def tail(self) -> InteractionTrace | None:
        return next(reversed(self.turns.values())).latest if self.turns else None

    def latest(self, turn_id: TurnId) -> InteractionTrace | None:
        turn = self.turns.get(turn_id)
        return turn.latest if turn else None

    def revision(self, turn_id: TurnId, revision: int) -> InteractionTrace | None:
        turn = self.turns.get(turn_id)
        if turn is None or not 1 <= revision <= turn.revision:
            return None
        return turn.latest if turn.revision == revision else turn.restore(revision)

    def state(self, turn_id: TurnId) -> DeferredTurnState | None:
        entry = self.deferred.get(turn_id)
        return entry.state if entry else None

    def apply(self, frame: Frame, live: dict[TurnId, InteractionTrace] | None = None) -> Self:
        if frame.position != self.position + 1 or frame.scope != self.scope or frame.empty():
            raise ConversationOperationConflict("会话日志位置或作用域错误")
        if frame.creation is not None:
            header = frame.creation.header
            if self.creation or scope_key(header.principal, header.session_id) != self.scope:
                raise ConversationOperationConflict("会话身份已绑定或作用域错误")
        turns = self.turns.copy()
        for key, delta in frame.changes.items():
            if key not in turns:
                raise ConversationOperationConflict("修订引用未知轮次")
            turns[key] = turns[key].extend(delta, live.get(key) if live else None)
        for trace in frame.starts:
            if (
                scope_key(trace.principal, trace.session_id) != self.scope
                or trace.turn_id in turns
                or trace.revision != 1
            ):
                raise ConversationOperationConflict("初始轮次已存在或作用域错误")
            predecessor = next(reversed(turns.values()), None)
            turns[trace.turn_id] = TurnHistory(trace, predecessor.revision if predecessor else None)
        if any(key not in turns for key in chain(frame.deferred, frame.retries, frame.interactions)):
            raise ConversationOperationConflict("会话日志引用未知轮次")
        sandbox = self.sandbox
        if frame.commit:
            for item in frame.commit.items:
                if isinstance(item, SessionSandboxModeChanged):
                    if item.selection.revision != (sandbox.revision if sandbox else 0) + 1:
                        raise ConversationOperationConflict("沙箱选择修订不连续")
                    sandbox = item.selection
        return replace(
            self,
            position=frame.position,
            last_start_ns=frame.recorded_ns if frame.starts else self.last_start_ns,
            turns=turns,
            creation=frame.creation or self.creation,
            inputs=self.inputs | {e.item.client_request_id: e for e in frame.inputs},
            contexts=self.contexts | {(e.fact.producer, e.fact.event_id): e for e in frame.contexts},
            plans=self.plans | {e.command.client_request_id: e for e in frame.plans},
            goals=(*self.goals, *frame.goals),
            model=frame.model or self.model,
            sandbox=sandbox,
            deferred=self.deferred | frame.deferred,
            interactions={k: v for k, v in (self.interactions | frame.interactions).items() if v is not None},
            retries={k: v for k, v in (self.retries | frame.retries).items() if v is not None},
            commits=(*self.commits, frame.commit) if frame.commit else self.commits,
        )
