"""Public agent API with lazy imports to keep module boundaries acyclic."""

from __future__ import annotations

from importlib import import_module

_EXPORTS = {
    "AgentRuntime": (".runtime", "AgentRuntime"),
    "AgentService": (".service", "AgentService"),
    "ExecutableInvocation": ("personal_agent.execution.contracts.invocation", "ExecutableInvocation"),
    "VerificationResult": ("personal_agent.application.verifier", "VerificationResult"),
    "PROCEDURE_CATALOG": ("personal_agent.runtime.procedure_runtime", "PROCEDURE_CATALOG"),
    "ProcedureApplicabilityResolver": (
        "personal_agent.runtime.procedure_runtime", "ProcedureApplicabilityResolver",
    ),
}

__all__ = list(_EXPORTS)


def __getattr__(name: str):
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(name)
    module_name, attribute = target
    value = getattr(import_module(module_name, __name__), attribute)
    globals()[name] = value
    return value
