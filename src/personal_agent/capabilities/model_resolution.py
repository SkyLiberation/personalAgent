"""Single admission and grant boundary for every model invocation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Generic

from personal_agent.capabilities.contracts.model import (
    ModelCallIntent,
    ModelCapacityCheck,
    ModelEgressDestination,
    ModelInvocationDenial,
    ModelInvocationGrant,
    ModelInvocationContinuation,
    ModelResponseSink,
    SkillActivationDecision,
    SkillContextGrant,
    StructuredModelClient,
    StructuredModelRequest,
    StructuredModelResponse,
    StructuredOutputT,
)


class ModelInvocationDenied(PermissionError):
    def __init__(self, denial: ModelInvocationDenial) -> None:
        super().__init__(denial.message)
        self.denial = denial


@dataclass(frozen=True, slots=True)
class ModelInvocationAudit:
    intent: ModelCallIntent
    skill_decision: SkillActivationDecision
    skill_context_grant: SkillContextGrant
    invocation_grant: ModelInvocationGrant


class ModelInvocationAdmission:
    def __init__(self, *, max_output_tokens: int = 131_072) -> None:
        self.max_output_tokens = max_output_tokens

    def grant(
        self,
        intent: ModelCallIntent,
        *,
        provider: str,
        model: str,
        destination: ModelEgressDestination | None = None,
    ) -> ModelInvocationGrant:
        if not intent.context_projection_ref:
            raise ModelInvocationDenied(
                ModelInvocationDenial(
                    call_id=intent.call_id,
                    reason_code="context_projection_missing",
                    message="model invocation requires a context projection reference",
                )
            )
        if (
            intent.max_output_tokens is not None
            and intent.max_output_tokens > self.max_output_tokens
        ):
            raise ModelInvocationDenied(
                ModelInvocationDenial(
                    call_id=intent.call_id,
                    reason_code="output_budget_exceeded",
                    message="model invocation exceeds the configured output budget",
                )
            )
        is_local = destination.trust == "local" if destination is not None else provider == "local"
        if intent.sensitivity == "restricted" and not is_local:
            raise ModelInvocationDenied(
                ModelInvocationDenial(
                    call_id=intent.call_id,
                    reason_code="restricted_egress_denied",
                    message="restricted context cannot be sent to an external model provider",
                )
            )
        return ModelInvocationGrant(
            call_id=intent.call_id,
            purpose=intent.purpose,
            provider=provider,
            model=model,
            destination=destination,
            allowed_egress="sensitive"
            if intent.sensitivity == "confidential"
            else "content",
            context_projection_ref=intent.context_projection_ref,
            max_output_tokens=intent.max_output_tokens,
        )


def model_call_intent(request: StructuredModelRequest[Any], call_id: str | None = None) -> ModelCallIntent:
    return ModelCallIntent(
        **({"call_id": call_id} if call_id else {}),
        purpose=request.operation,
        operation=request.operation,
        context_projection_ref=request.context_projection_ref,
        sensitivity=request.sensitivity,
        structured_output_contract=request.output_type.__name__ if request.kind == "structured" else request.kind,
        max_output_tokens=request.max_tokens,
    )


class GovernedModelClient(Generic[StructuredOutputT]):
    """Protocol façade: creates a one-call grant before touching the provider."""

    def __init__(
        self,
        delegate: StructuredModelClient,
        *,
        provider: str,
        model: str,
        admission: ModelInvocationAdmission | None = None,
    ) -> None:
        self._delegate = delegate
        self.provider = provider
        self.model = model
        self._admission = admission or ModelInvocationAdmission()
        self.last_audit: ModelInvocationAudit | None = None

    @property
    def transport(self) -> StructuredModelClient:
        """Return the admitted provider transport for composition diagnostics."""
        return self._delegate

    def measure_capacity(self, request: StructuredModelRequest[Any]) -> ModelCapacityCheck | None:
        """Local measurement performs no model invocation and creates no egress grant."""
        return self._delegate.measure_capacity(request)

    def generate(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        *,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        intent = model_call_intent(request, continuation.invocation_id if continuation else None)
        skill_decision = SkillActivationDecision(
            call_id=intent.call_id,
            reason_codes=("no_contextual_skill_required",),
        )
        skill_grant = SkillContextGrant(call_id=intent.call_id)
        grant = self._admission.grant(intent, provider=self.provider, model=self.model)
        self.last_audit = ModelInvocationAudit(
            intent, skill_decision, skill_grant, grant
        )
        response = self._delegate.generate(
            request, response_sink=response_sink, continuation=continuation,
            before_send=before_send,
        )
        if grant.call_id != intent.call_id or grant.purpose != request.operation:
            raise RuntimeError("model invocation grant scope mismatch")
        return response


__all__ = [
    "GovernedModelClient",
    "ModelInvocationAdmission",
    "ModelInvocationAudit",
    "ModelInvocationDenied",
]
