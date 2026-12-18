"""Model selection and submission for one agent driver."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import (
    InteractionTrace,
    StepModelBinding,
)
from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition,
    ModelCapacityCheck,
    ModelInvocationContinuation,
    ModelResponseSink,
    ModelRuntime,
    PreparedModelCall,
    StreamConsumer,
    StructuredModelRequest,
    StructuredModelResponse,
    StructuredOutputT,
)
from personal_agent.capabilities.events import CapabilityEvents, ModelGeneration
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from personal_agent.plugins.core.session_data.operations import StepReservations

OpenStream = Callable[[ExecutionScope, str, tuple[ModelActionDefinition, ...], CapabilityEvents], StreamConsumer | None]


@dataclass(frozen=True, slots=True)
class DriverModels:
    runtime: ModelRuntime
    journal: ReadonlySessionData
    steps: StepReservations
    events: CapabilityEvents
    open_stream: OpenStream
    session_selection: bool

    @property
    def configured(self) -> bool:
        return self.session_selection or self.runtime.catalog.has_fixed_model

    def begin_step(self, trace: InteractionTrace) -> InteractionTrace:
        if not self.session_selection:
            return self.steps.begin_main_step(trace.turn_scope, None)
        catalog = self.runtime.catalog
        return self.steps.begin_main_step(
            trace.turn_scope, catalog.default_selection(), partial(catalog.transport_identity, principal=trace.principal),
        )

    def prepare(self, principal: AuthenticatedPrincipal, binding: StepModelBinding | None) -> PreparedModelCall:
        """Use the same selection for initial preparation, overflow replacement and resumed dispatch."""
        if not self.session_selection:
            return self.runtime.prepare_fixed()
        if binding is None or binding.selection is None:
            raise ConversationOperationConflict("主模型准备缺少本步骤的固定选择")
        return self.runtime.prepare_call(
            binding.selection, principal=principal, expected_transport_id=binding.transport_id,
        )

    def submit(
        self, request: StructuredModelRequest[StructuredOutputT], continuation: ModelInvocationContinuation,
        scope: ExecutionScope, *, sink: ModelResponseSink, prepared: PreparedModelCall | None,
        before_send: Callable[[ModelCapacityCheck | None, bool], None],
    ) -> StructuredModelResponse[StructuredOutputT]:
        main = request.operation == "agent_interaction_turn"
        if main and self.session_selection:
            record = self.journal.get(scope.turn_id).pending_main_decision
            if (record is None or record.invocation_id != continuation.invocation_id
                    or record.step_binding is None or record.step_binding.selection is None):
                raise ConversationOperationConflict("主模型派发缺少本步骤的固定选择")
            recovered = self.runtime.recover(request, continuation=continuation, response_sink=sink)
            if recovered is not None:
                return recovered
            client = prepared or self.prepare(scope.principal, record.step_binding)
        else:
            client = prepared or self.runtime.prepare_fixed()

        consumer = self.open_stream(scope, continuation.invocation_id, request.action_definitions, self.events) if main else None
        send = partial(client.stream, consume=consumer) if consumer is not None else client.generate
        return self.events.invoke(
            ModelGeneration(scope, continuation.invocation_id, request.operation),
            lambda: send(
                request, response_sink=sink, continuation=continuation,
                before_send=lambda capacity: before_send(capacity, main),
            ),
        )
