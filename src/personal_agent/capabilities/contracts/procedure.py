"""Governed procedure contracts.

Procedures protect domain invariants for durable transactions. They are not
task routes and never infer intent from raw user text.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal, Protocol

from pydantic import BaseModel

from personal_agent.capabilities.contracts.execution import CapabilityRequirement

ProcedureStatus = Literal["eligible", "mandatory", "ineligible"]
ProcedureBranchPolicy = Literal["continue", "clarify", "abort", "human_select", "branch"]

PROCEDURE_END = "END"
PROCEDURE_CLARIFY = "clarify"
PROCEDURE_ABORT = "abort"
PROCEDURE_SENTINELS = frozenset({PROCEDURE_END, PROCEDURE_CLARIFY, PROCEDURE_ABORT})


@dataclass(frozen=True, slots=True)
class ProcedureCondition:
    condition: str
    target: str


@dataclass(frozen=True, slots=True)
class ProcedureApplicability:
    semantic_domains: tuple[str, ...]
    resource_types: tuple[str, ...] = ()
    operations: tuple[str, ...] = ()
    required_side_effect_classes: tuple[str, ...] = ()
    mandatory: bool = False


@dataclass(frozen=True, slots=True)
class ProcedureNodeSpec:
    node_id: str
    kind: str
    description: str
    depends_on: tuple[str, ...] = ()
    domain_handler: str | None = None
    capability_requirement: CapabilityRequirement | None = None
    handler_input: dict[str, object] = field(default_factory=dict)
    expected_output: str = ""
    success_criteria: str = ""
    risk_level: str = "low"
    requires_confirmation: bool = False
    on_failure: str = "skip"
    execution_mode: str = "deterministic"
    max_iterations: int = 3
    llm_decision_node: str | None = None
    side_effects: tuple[str, ...] = ()
    hitl_policy: str = "none"
    recovery_policy: str = "skip"
    branch_policy: ProcedureBranchPolicy = "continue"
    conditional_edges: tuple[ProcedureCondition, ...] = ()

@dataclass(frozen=True, slots=True)
class ProcedureDefinition:
    procedure_id: str
    version: str
    purpose: str
    applicability: ProcedureApplicability
    nodes: tuple[ProcedureNodeSpec, ...]
    input_schema: dict[str, object] = field(default_factory=dict)
    output_schema: dict[str, object] = field(default_factory=dict)
    invariants: tuple[str, ...] = ()
    confirmation_policy: str = "none"
    idempotency_policy: str = "node"
    recovery_policy: str = "branch"
    evidence_required: bool = False

    def to_definition_payload(self) -> dict[str, object]:
        nodes: list[dict[str, object]] = []
        for node in self.nodes:
            payload = asdict(node)
            requirement = node.capability_requirement
            payload["capability_requirement"] = (
                requirement.model_dump(mode="json") if requirement is not None else None
            )
            nodes.append(payload)
        return {
            "procedure_id": self.procedure_id,
            "version": self.version,
            "purpose": self.purpose,
            "applicability": asdict(self.applicability),
            "nodes": nodes,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "invariants": list(self.invariants),
            "confirmation_policy": self.confirmation_policy,
            "idempotency_policy": self.idempotency_policy,
            "recovery_policy": self.recovery_policy,
            "evidence_required": self.evidence_required,
        }

    @classmethod
    def from_definition_payload(cls, payload: dict[str, object]) -> "ProcedureDefinition":
        applicability = ProcedureApplicability(**dict(payload.get("applicability") or {}))
        nodes = []
        for raw in payload.get("nodes") or ():
            values = dict(raw)
            requirement = values.get("capability_requirement")
            values["capability_requirement"] = (
                CapabilityRequirement.model_validate(requirement)
                if requirement else None
            )
            values["conditional_edges"] = tuple(
                ProcedureCondition(**dict(edge))
                for edge in values.get("conditional_edges") or ()
            )
            for field_name in (
                "depends_on", "side_effects",
            ):
                values[field_name] = tuple(values.get(field_name) or ())
            nodes.append(ProcedureNodeSpec(**values))
        return cls(
            procedure_id=str(payload.get("procedure_id") or ""),
            version=str(payload.get("version") or ""),
            purpose=str(payload.get("purpose") or ""),
            applicability=applicability,
            nodes=tuple(nodes),
            input_schema=dict(payload.get("input_schema") or {}),
            output_schema=dict(payload.get("output_schema") or {}),
            invariants=tuple(payload.get("invariants") or ()),
            confirmation_policy=str(payload.get("confirmation_policy") or "none"),
            idempotency_policy=str(payload.get("idempotency_policy") or "node"),
            recovery_policy=str(payload.get("recovery_policy") or "branch"),
            evidence_required=bool(payload.get("evidence_required", False)),
        )


class ProcedureCandidate(BaseModel):
    procedure_id: str
    version: str
    goal_id: str
    purpose: str
    status: ProcedureStatus
    matched_requirements: tuple[str, ...] = ()
    rejected_reasons: tuple[str, ...] = ()
    side_effect_class: str = "none"
    requires_confirmation: bool = False


class ProcedureCatalogPort(Protocol):
    def get(self, procedure_id: str, version: str | None = None) -> ProcedureDefinition: ...
    def all_specs(self) -> tuple[ProcedureDefinition, ...]: ...


__all__ = [
    "PROCEDURE_ABORT", "PROCEDURE_CLARIFY", "PROCEDURE_END", "PROCEDURE_SENTINELS",
    "ProcedureApplicability", "ProcedureCandidate", "ProcedureCatalogPort",
    "ProcedureCondition", "ProcedureDefinition", "ProcedureNodeSpec",
]
