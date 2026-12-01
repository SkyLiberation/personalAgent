"""Catalog, applicability and validation for governed procedures."""

from __future__ import annotations

from personal_agent.runtime.contracts.task import (
    TaskRuntimeProjection,
    TaskContract,
    materialize_goals,
)
from personal_agent.capabilities.contracts.procedure import (
    PROCEDURE_SENTINELS,
    ProcedureCandidate,
    ProcedureDefinition,
)


class ProcedureDefinitionError(ValueError):
    pass


class ProcedureSpecValidator:
    def validate(self, spec: ProcedureDefinition) -> None:
        if not spec.procedure_id or not spec.version or not spec.nodes:
            raise ProcedureDefinitionError("procedure requires identity, version, and nodes")
        node_ids = [node.node_id for node in spec.nodes]
        if len(node_ids) != len(set(node_ids)):
            raise ProcedureDefinitionError("procedure node IDs must be unique")
        known = set(node_ids)
        graph: dict[str, set[str]] = {}
        for node in spec.nodes:
            missing = set(node.depends_on) - known
            if missing:
                raise ProcedureDefinitionError(
                    f"procedure node {node.node_id} has unknown dependencies: {sorted(missing)}"
                )
            for edge in node.conditional_edges:
                if edge.target not in known and edge.target not in PROCEDURE_SENTINELS:
                    raise ProcedureDefinitionError(
                        f"procedure node {node.node_id} has unknown edge target {edge.target}"
                    )
            if node.kind == "tool_call" and not (
                node.domain_handler or node.capability_requirement
            ):
                raise ProcedureDefinitionError(
                    f"tool node {node.node_id} needs a domain handler or capability requirement"
                )
            graph[node.node_id] = set(node.depends_on)
        self._validate_acyclic(graph)

    @staticmethod
    def _validate_acyclic(graph: dict[str, set[str]]) -> None:
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(node_id: str) -> None:
            if node_id in visiting:
                raise ProcedureDefinitionError("procedure dependencies contain a cycle")
            if node_id in visited:
                return
            visiting.add(node_id)
            for dependency in graph[node_id]:
                visit(dependency)
            visiting.remove(node_id)
            visited.add(node_id)

        for node_id in graph:
            visit(node_id)


class ProcedureCatalog:
    def __init__(self, specs: tuple[ProcedureDefinition, ...]) -> None:
        validator = ProcedureSpecValidator()
        self._specs: dict[tuple[str, str], ProcedureDefinition] = {}
        self._latest: dict[str, ProcedureDefinition] = {}
        for spec in specs:
            validator.validate(spec)
            key = (spec.procedure_id, spec.version)
            if key in self._specs:
                raise ProcedureDefinitionError(f"duplicate procedure definition: {key}")
            self._specs[key] = spec
            self._latest[spec.procedure_id] = spec

    def get(self, procedure_id: str, version: str | None = None) -> ProcedureDefinition:
        spec = self._latest.get(procedure_id) if version is None else self._specs.get((procedure_id, version))
        if spec is None:
            raise KeyError(f"unknown procedure: {procedure_id}@{version or 'latest'}")
        return spec

    def all_specs(self) -> tuple[ProcedureDefinition, ...]:
        return tuple(self._specs.values())


class ProcedureApplicabilityResolver:
    """Specification-based filter over structured task state."""

    def __init__(self, catalog: ProcedureCatalog) -> None:
        self._catalog = catalog

    def resolve(self, task: TaskContract, ledger: TaskRuntimeProjection) -> tuple[ProcedureCandidate, ...]:
        candidates: list[ProcedureCandidate] = []
        for goal in materialize_goals(task, ledger):
            if goal.status in {"verified", "degraded", "abandoned"}:
                continue
            resources = task.resources_for_goal(goal.goal_id)
            for spec in self._catalog.all_specs():
                candidates.append(self._evaluate(spec, goal.goal_id, resources))
        return tuple(candidates)

    @staticmethod
    def _evaluate(spec: ProcedureDefinition, goal_id: str, resources) -> ProcedureCandidate:
        applicability = spec.applicability
        domains = {item.semantic_domain for item in resources}
        resource_types = {value for item in resources for value in item.resource_types}
        operations = {value for item in resources for value in item.required_operations}
        reasons: list[str] = []
        matched: list[str] = []
        if applicability.semantic_domains and not domains.intersection(applicability.semantic_domains):
            reasons.append("semantic_domain")
        else:
            matched.append("semantic_domain")
        if applicability.resource_types and not resource_types.intersection(applicability.resource_types):
            reasons.append("resource_type")
        elif applicability.resource_types:
            matched.append("resource_type")
        if applicability.operations and not operations.intersection(applicability.operations):
            reasons.append("operation")
        elif applicability.operations:
            matched.append("operation")
        status = "ineligible" if reasons else ("mandatory" if applicability.mandatory else "eligible")
        side_effects = {
            effect for node in spec.nodes for effect in node.side_effects if effect != "none"
        }
        return ProcedureCandidate(
            procedure_id=spec.procedure_id,
            version=spec.version,
            goal_id=goal_id,
            purpose=spec.purpose,
            status=status,
            matched_requirements=tuple(matched),
            rejected_reasons=tuple(reasons),
            side_effect_class=next(iter(sorted(side_effects)), "none"),
            requires_confirmation=spec.confirmation_policy != "none",
        )


PROCEDURE_CATALOG = ProcedureCatalog(())


__all__ = [
    "PROCEDURE_CATALOG", "ProcedureApplicabilityResolver", "ProcedureCatalog",
    "ProcedureDefinitionError", "ProcedureSpecValidator",
]
