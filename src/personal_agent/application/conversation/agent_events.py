"""Typed, ordered Agent stages scoped to one serving runtime."""

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from threading import Lock
from typing import ClassVar, Literal
from uuid import uuid4

from pluggy import PluginManager

from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.subscriptions import Bindings, EventSelection, notify

from .errors import (
    ConversationFailureReason,
    ConversationSteeringPending,
    ConversationTurnBlocked,
    ConversationTurnPending,
)
from .model_history import StepFeedback
from .models import ConversationTurnDisposition, ConversationTurnView, InteractionTrace, TurnSteering
from .request_hooks import (
    PROJECT,
    ContextPlugin,
    ConversationContextHooks,
    LoopDecisionProjection,
    OverflowRecovery,
    RequestPreparation,
    hookimpl,
    hookspec,
)
from .session_events import SessionConsumer, TurnLifecycle, TurnSubscriptions
from .session_goal import GoalRoundPolicy


@dataclass(frozen=True, slots=True)
class AgentCreated:
    scope: ExecutionScope
    activation_id: str
    type: ClassVar[str] = "agent/created"


@dataclass(frozen=True, slots=True)
class AgentDisposed:
    scope: ExecutionScope
    activation_id: str
    type: ClassVar[str] = "agent/disposed"


@dataclass(frozen=True, slots=True)
class AgentRequest:
    scope: ExecutionScope
    step: int
    invocation_id: str
    type: ClassVar[str] = "agent/request"


@dataclass(frozen=True, slots=True)
class AgentRequestError:
    scope: ExecutionScope
    reason: ConversationFailureReason
    type: ClassVar[str] = "agent/request-error"


@dataclass(frozen=True, slots=True)
class AssistantStream:
    scope: ExecutionScope
    invocation_id: str
    attempt_id: str
    chunk: int
    type: ClassVar[str] = "agent/assistant-stream"


@dataclass(frozen=True, slots=True)
class InboxClaimed:
    scope: ExecutionScope
    after_step: int
    type: ClassVar[str] = "agent/inbox/claimed"


@dataclass(frozen=True, slots=True)
class AgentStatus:
    scope: ExecutionScope
    status: ConversationTurnDisposition | Literal["running", "blocked", "pending", "steered", "error"]
    type: ClassVar[str] = "agent/status"


@dataclass(frozen=True, slots=True)
class AgentError:
    scope: ExecutionScope
    error_type: str
    type: ClassVar[str] = "agent/error"


@dataclass(frozen=True, slots=True)
class AgentPreStep:
    scope: ExecutionScope
    revision: int
    after_step: int
    type: ClassVar[str] = "agent/pre-step"


@dataclass(frozen=True, slots=True)
class AgentTurnStopping:
    scope: ExecutionScope
    step: int
    type: ClassVar[str] = "agent/turn-stopping"


AgentEvent = (AgentCreated | AgentDisposed | AgentStatus | AgentError | AgentPreStep | AgentTurnStopping
              | AgentRequest | AgentRequestError | AssistantStream | InboxClaimed)


@dataclass(frozen=True, slots=True)
class StepProposal:
    event: AgentPreStep
    steering: tuple[TurnSteering, ...]


class _AgentHooks:
    @hookspec
    def activate(self, event: AgentCreated, resources: ExitStack) -> None: ...

    @hookspec(firstresult=True)
    def guard(self, proposal: StepProposal) -> Literal["block"] | None: ...

    @hookspec(firstresult=True)
    def stopping(self, event: AgentTurnStopping, pending: Callable[[], bool]) -> bool | None: ...

    @hookspec
    def committed(self, trace: InteractionTrace, prompts: PromptCatalog) -> None: ...

    @hookspec
    def step_feedback(self, scope: ExecutionScope, step: int) -> tuple[str, ...]: ...


# Pluggy runs trylast implementations in registration order.
@dataclass(frozen=True, slots=True, eq=False, kw_only=True)
class _Selected:
    selection: EventSelection = EventSelection()


@dataclass(frozen=True, slots=True, eq=False)
class StepGuard(_Selected):
    decide: Callable[[StepProposal], Literal["block"] | None]

    @hookimpl(trylast=True)
    def guard(self, proposal: StepProposal) -> Literal["block"] | None:
        event = proposal.event
        if self.selection.includes(event.scope, event.type):
            return self.decide(proposal)
        return None


@dataclass(frozen=True, slots=True, eq=False)
class Activation(_Selected):
    enter: Callable[[AgentCreated], Callable[[], None]]

    @hookimpl(trylast=True)
    def activate(self, event: AgentCreated, resources: ExitStack) -> None:
        if self.selection.includes(event.scope, event.type):
            resources.callback(self.enter(event))


@dataclass(frozen=True, slots=True, eq=False)
class DecisionExtension(_Selected):
    """Fold newly settled facts before the next request, then serve only visible feedback."""

    consume: SessionConsumer
    feedback: StepFeedback
    positions: dict[ExecutionScope, TurnLifecycle] = field(default_factory=dict, kw_only=True, repr=False)

    def __post_init__(self) -> None:
        if not callable(self.consume) or not callable(self.feedback):
            raise TypeError("决策准备扩展必须同时提供事件处理和反馈查询")

    @hookimpl(trylast=True)
    def committed(self, trace: InteractionTrace, prompts: PromptCatalog) -> None:
        if self.selection.includes(trace.turn_scope, AgentPreStep.type):
            position = self.positions.setdefault(trace.turn_scope, TurnLifecycle())
            position.advance(trace, self.consume, prompts)

    @hookimpl(trylast=True)
    def step_feedback(self, scope: ExecutionScope, step: int) -> tuple[str, ...]:
        return self.feedback(scope, step) if self.selection.includes(scope, AgentPreStep.type) else ()


@dataclass(frozen=True, slots=True, eq=False)
class TurnStopping(_Selected):
    before_answer: Callable[[AgentTurnStopping], None]

    def __post_init__(self) -> None:
        if not callable(self.before_answer):
            raise TypeError("终答前扩展必须提供可调用的处理器")

    @hookimpl(trylast=True)
    def stopping(self, event: AgentTurnStopping, pending: Callable[[], bool]) -> bool | None:
        if self.selection.includes(event.scope, event.type):
            if pending():
                return True
            self.before_answer(event)
        return None


AgentExtension = DecisionExtension | TurnStopping | StepGuard | Activation


@dataclass(slots=True)
class _Active:
    platform: str
    tools: tuple[tuple[str, str], ...] | None = None


class AgentEvents:
    """Per-service controls. One activation owns all temporary driver resources."""

    def __init__(self, prompts: PromptCatalog, subscriptions: TurnSubscriptions, *,
                 context: ConversationContextHooks, goal: GoalRoundPolicy) -> None:
        self._manager = PluginManager(PROJECT)
        self._manager.add_hookspecs(_AgentHooks)
        self._manager.add_hookspecs(ContextPlugin)
        for plugin in context.plugins:
            self._manager.register(plugin)
        self._manager.check_pending()
        self._hooks = self._manager.hook
        self.read_history = context.read_history
        self.goal = goal
        self._active: dict[ExecutionScope, _Active] = {}
        self._lock = Lock()
        self._subscriptions = subscriptions
        self._prompts = prompts
        self.observers = Bindings[Callable[[AgentEvent], None]]()

    @contextmanager
    def bind(self, extension: AgentExtension, *, selection: EventSelection = EventSelection()) -> Iterator[None]:
        if not isinstance(extension, (DecisionExtension, TurnStopping, StepGuard, Activation)):
            raise TypeError("未知 Agent 扩展")
        if extension.selection != EventSelection():
            if selection != EventSelection():
                raise ValueError("同步扩展的作用域只能指定一次")
            selection = extension.selection
        if selection.kinds is not None:
            raise ValueError("同步扩展由类型指定阶段")
        with ExitStack() as resources:
            if isinstance(extension, DecisionExtension):
                bound = replace(extension, selection=selection, positions=resources.enter_context(self._subscriptions.subscribe()))
            else:
                bound = replace(extension, selection=selection)
            with self._lock:
                self._manager.register(bound, name=str(id(extension)))
            try:
                yield
            finally:
                with self._lock:
                    self._manager.unregister(bound)

    def visible(self, scope: ExecutionScope) -> bool:
        if scope.turn_id is None or scope.session_id is None or scope.session_id.startswith("child_"):
            return False
        turn = ExecutionScope(principal=scope.principal, session_id=scope.session_id, turn_id=scope.turn_id)
        with self._lock:
            return (active := self._active.get(turn)) is not None and active.platform == "web"

    def drive(self, trace: InteractionTrace, advance: Callable[[], ConversationTurnView]) -> ConversationTurnView:
        scope = trace.turn_scope
        created = AgentCreated(scope, uuid4().hex)
        with self._lock:
            if scope in self._active:
                raise ConversationTurnBlocked(trace.turn_id)
            self._active[scope] = _Active(trace.source_platform)
        try:
            notify(self.observers, created)
            with ExitStack() as resources:
                self._hooks.activate(event=created, resources=resources)
                notify(self.observers, AgentStatus(scope, "running"))
                view = advance()
        except ConversationSteeringPending:
            notify(self.observers, AgentStatus(scope, "steered"))
            raise
        except ConversationTurnPending:
            notify(self.observers, AgentStatus(scope, "pending"))
            raise
        except ConversationTurnBlocked:
            notify(self.observers, AgentStatus(scope, "blocked"))
            raise
        except Exception as exc:
            notify(self.observers, AgentError(scope, type(exc).__name__))
            notify(self.observers, AgentStatus(scope, "error"))
            raise
        else:
            notify(self.observers, AgentStatus(scope, view.disposition))
        finally:
            notify(self.observers, AgentDisposed(scope, created.activation_id))
            with self._lock:
                del self._active[scope]
        return view

    def claimed(self, trace: InteractionTrace, previous: int) -> None:
        for item in trace.steering[previous:]:
            notify(self.observers, InboxClaimed(trace.turn_scope, item.after_step))

    def pre_step(self, trace: InteractionTrace) -> bool:
        event = AgentPreStep(trace.turn_scope, trace.revision, trace.last_settled_step)
        notify(self.observers, event)
        if self.goal(trace) == "superseded":
            return False
        proposal = StepProposal(event, tuple(x for x in trace.steering if x.after_step == event.after_step))
        if self._hooks.guard(proposal=proposal) is not None:
            raise ConversationTurnBlocked(trace.turn_id)
        return True

    def request(self, trace: InteractionTrace, preparation: RequestPreparation) -> LoopDecisionProjection:
        step = trace.preparing_model_step
        assert step is not None
        notify(self.observers, AgentRequest(trace.turn_scope, step.step_no, step.invocation_id))
        result = self._hooks.prepare_decision(event=preparation)
        if result is not None:
            return result
        projection = preparation.build()
        return projection.with_capacity(preparation.measure(projection.request))

    def request_failed(self, trace: InteractionTrace, reason: ConversationFailureReason) -> None:
        notify(self.observers, AgentRequestError(trace.turn_scope, reason))

    @property
    def can_recover_overflow(self) -> bool:
        return bool(self._hooks.recover_overflow.get_hookimpls())

    def recover(self, event: OverflowRecovery) -> LoopDecisionProjection | None:
        return self._hooks.recover_overflow(event=event)

    def catalog_changed(self, scope: ExecutionScope, tools: tuple[tuple[str, str], ...]) -> bool:
        with self._lock:
            active = self._active.get(scope)
            if active is None or active.tools == tools:
                return False
            active.tools = tools
            return True

    def stream(self, scope: ExecutionScope, invocation_id: str) -> Callable[[str, int], None] | None:
        if not self.observers:
            return None
        with self._lock:
            active = self._active.get(scope)

        def received(attempt_id: str, chunk: int) -> None:
            with self._lock:
                if active is None or self._active.get(scope) is not active:
                    return
            notify(self.observers, AssistantStream(scope, invocation_id, attempt_id, chunk))
        return received

    def consume_committed(self, trace: InteractionTrace) -> None:
        self._hooks.committed(trace=trace, prompts=self._prompts)

    @property
    def feedback(self) -> StepFeedback | None:
        return self._feedback if self._hooks.step_feedback.get_hookimpls() else None

    def _feedback(self, scope: ExecutionScope, step: int) -> tuple[str, ...]:
        return tuple(message for batch in self._hooks.step_feedback(scope=scope, step=step) for message in batch)

    def before_answer(self, scope: ExecutionScope, step: int, pending: Callable[[], bool]) -> None:
        event = AgentTurnStopping(scope, step)
        notify(self.observers, event)
        self._hooks.stopping(event=event, pending=pending)
