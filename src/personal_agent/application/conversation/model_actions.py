"""Conversation model actions over the provider-neutral model Port.

The capability projection remains the visibility owner. This module materializes
that already-filtered projection as exact provider actions and decodes selected
wire actions back into existing Application proposals. It does not authorize or
execute anything.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
import json
import re
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.validators import validator_for
from jsonschema.exceptions import ValidationError as SchemaValidationError
from pydantic import ValidationError

from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition,
    ModelActionInvocation,
    ModelAssistantMessage,
    ModelToolBranch,
    StructuredOutputFailure,
    StructuredOutputFailureCode,
)
from personal_agent.kernel.decimal_integer import read_decimal_integer
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from .models import (
    ActionProtocolDiagnostic,
    DecisionFeedback,
    AnswerResultInvocation,
    EffectiveCapabilities,
    ToolCallProposal,
)
from .control_tools import ControlToolCall
from .file_tools import project_file_actions, select_file_source
from personal_agent.application.workspace.files import WORKSPACE_EDIT, WORKSPACE_READ
from .tool_requests import DIRECT_BRANCH, ToolRequestCompiler, project_tool_action, project_tool_branch

_MODEL_INTEGER_MAX_DIGITS = 18
_SAFE_FIELD_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_RUNTIME_FIELD_NAMES = frozenset(
    {
        "action_id",
        "agent_id",
        "arguments",
        "kind",
    }
)


def project_test_mode_tools(definitions: tuple[ModelActionDefinition, ...], *,
                            enabled: bool) -> tuple[ModelActionDefinition, ...]:
    if not enabled:
        return definitions
    return tuple(action for action in definitions if action.control is None and action.kind != "answer_result")


def build_model_action_definitions(
    capabilities: EffectiveCapabilities,
    *,
    experiment_run: bool = False,
    control_actions: tuple[ModelActionDefinition, ...] = (),
    answer_actions: tuple[ModelActionDefinition, ...] = (),
    prompts: PromptCatalog = DEFAULT_PROMPTS,
    repeatable_tools: frozenset[str] = frozenset(),
) -> tuple[ModelActionDefinition, ...]:
    """Project visible business operations and typed control actions."""
    definitions: list[ModelActionDefinition] = []
    file_definitions, file_actions = project_file_actions(
        capabilities.tools, prompts=prompts,
    )
    for capability in capabilities.tools:
        if capability.name in {WORKSPACE_READ, WORKSPACE_EDIT}:
            continue
        if file_action := file_definitions.get(capability.name):
            definitions.append(file_action)
            continue
        definitions.append(
            project_tool_action(
                capability, prompts=prompts,
                branches=(project_tool_branch(capability, repeatable=capability.name in repeatable_tools),),
            ),
        )
    definitions.extend(file_actions)
    definitions.extend(control_actions)
    definitions.extend(answer_actions)
    names = [definition.name for definition in definitions]
    if len(names) != len(set(names)):
        raise ValueError("model action wire-name collision")
    return tuple(definitions)


def model_visible_capability_policy(
    capabilities: EffectiveCapabilities,
    *,
    definitions: tuple[ModelActionDefinition, ...] | None = None,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> str:
    """Describe the constraints that affect selection of the declared actions."""
    current = definitions if definitions is not None else build_model_action_definitions(capabilities, prompts=prompts)
    tools = {item.name: item for item in capabilities.tools}
    rules = []
    for action in current:
        if action.kind == "tool" and action.control is None:
            tool = tools[action.target_name]
            notes = [
                prompts.get(f"conversation.context.policy.{key}").template
                for key, applies in (
                    ("planning_safe", tool.planning_safe), ("may_write", not tool.read_only),
                    ("no_safe_retry", not tool.safely_retryable), ("verified_artifact", tool.emits_verified_artifact),
                ) if applies
            ]
            if notes:
                rules.append(prompts.render("conversation.context.tool_policy", action_name=action.name, notes=" · ".join(notes)))
    return "\n".join((prompts.get("conversation.context.declared_tools").template, *rules))


def _definition_map(
    definitions: tuple[ModelActionDefinition, ...],
) -> dict[str, ModelActionDefinition]:
    mapping = {definition.name: definition for definition in definitions}
    if len(mapping) != len(definitions):
        raise StructuredOutputFailure(
            "agent_interaction_turn",
            "model action definitions contain duplicate wire names",
            reason_code="provider_action_definition_invalid",
        )
    return mapping


def _payload_failure_code(
    definition: ModelActionDefinition,
) -> StructuredOutputFailureCode:
    if definition.control is not None:
        return definition.control.payload_failure
    return {
        "tool": "provider_action_tool_payload_invalid",
        "agent": "provider_action_agent_payload_invalid",
        "answer_result": "provider_action_answer_result_payload_invalid",
    }[definition.kind]


def _declared_field_names(schema: dict[str, Any]) -> frozenset[str]:
    names = set(_RUNTIME_FIELD_NAMES)

    def collect(value: object) -> None:
        if isinstance(value, dict):
            properties = value.get("properties")
            if isinstance(properties, dict):
                names.update(str(name) for name in properties)
            for nested in value.values():
                collect(nested)
        elif isinstance(value, list):
            for nested in value:
                collect(nested)

    collect(schema)
    return frozenset(names)


def _field_path(
    location: tuple[object, ...],
    *,
    declared_fields: frozenset[str],
    reveal_invalid_action_field_names: bool,
) -> str:
    path = "$"
    for part in location:
        if isinstance(part, int) and part >= 0:
            path += f"[{part}]"
        elif (
            isinstance(part, str)
            and _SAFE_FIELD_NAME.fullmatch(part)
            and (part in declared_fields or reveal_invalid_action_field_names)
        ):
            path += f".{part}"
        else:
            path += ".<unexpected>"
    return path


def _validation_diagnostics(
    error: ValidationError,
    *,
    definition: ModelActionDefinition,
    prefix: tuple[object, ...] = (),
    reveal_invalid_action_field_names: bool,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    declared_fields = _declared_field_names(definition.input_schema)
    field_paths: list[str] = []
    error_types: list[str] = []
    for issue in error.errors(
        include_url=False,
        include_context=False,
        include_input=False,
    ):
        location = prefix + tuple(issue.get("loc", ()))
        field_paths.append(
            _field_path(
                location,
                declared_fields=declared_fields,
                reveal_invalid_action_field_names=(reveal_invalid_action_field_names),
            )
        )
        error_types.append(str(issue.get("type", "validation_error")))
    return tuple(field_paths), tuple(error_types)


def _payload_failure(
    *,
    action_name: str,
    definition: ModelActionDefinition,
    reason: str,
    field_paths: tuple[str, ...],
    error_types: tuple[str, ...],
    repair_hints: tuple[str, ...] = (),
) -> StructuredOutputFailure:
    return StructuredOutputFailure(
        "agent_interaction_turn",
        reason,
        reason_code=_payload_failure_code(definition),
        action_name=action_name,
        action_kind=definition.kind,
        field_paths=field_paths,
        error_types=error_types,
        repair_hints=repair_hints,
    )


def _wire_schema_error_details(error: SchemaValidationError) -> tuple[SchemaValidationError, ...]:
    """Locate invalid fields for nullable values and explicitly selected union branches."""
    if error.validator == "oneOf" and isinstance(error.instance, dict):
        discriminator = error.schema.get("discriminator", {})
        tag = error.instance.get(discriminator.get("propertyName"))
        if isinstance(tag, str):
            reference = discriminator.get("mapping", {}).get(tag)
            if reference is not None:
                branch = next((index for index, schema in enumerate(error.validator_value)
                               if schema.get("$ref") == reference), None)
                if branch is not None:
                    details = tuple(detail for child in error.context if child.schema_path[0] == branch
                                    for detail in _wire_schema_error_details(child))
                    return details or (error,)
    alternatives = error.validator_value if error.validator == "anyOf" else ()
    if len(alternatives) != 2 or {"type": "null"} not in alternatives:
        return (error,)
    children = tuple(child for child in error.context
                     if not (child.validator == "type" and child.validator_value == "null"))
    return tuple(detail for child in children for detail in _wire_schema_error_details(child)) or (error,)


_JSON_TYPE_NAMES = {
    dict: "object",
    list: "array",
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    type(None): "null",
}


def _wire_type_repair(
    error: SchemaValidationError,
    field_path: str,
    *,
    describe_path: Callable[[tuple[object, ...]], str],
    prompts: PromptCatalog,
) -> str | None:
    if error.validator != "type":
        return None
    expected = error.validator_value
    actual = _JSON_TYPE_NAMES.get(type(error.instance))
    if actual is None:
        return None
    if expected == "integer":
        number = read_decimal_integer(error.instance, max_digits=_MODEL_INTEGER_MAX_DIGITS)
        if (
            number is not None
            and not {"$ref", "$dynamicRef", "allOf", "anyOf", "oneOf", "if", "not"}.intersection(error.schema)
            and Draft202012Validator(error.schema).is_valid(number)
        ):
            return prompts.render("conversation.action_integer_literal_repair", field_path=field_path,
                actual_value=json.dumps(error.instance), number=number)
    if expected == "array" and isinstance(error.instance, dict) and len(error.instance) == 1:
        member, value = next(iter(error.instance.items()))
        if isinstance(value, list):
            return prompts.render(
                "conversation.action_array_wrapper_repair",
                field_path=field_path,
                array_path=describe_path((*error.absolute_path, member)),
            )
    return prompts.render(
        "conversation.action_type_repair",
        field_path=field_path,
        expected=expected if isinstance(expected, str) else " / ".join(expected),
        actual=actual,
    )


def _read_tool_arguments(
    arguments: dict[str, Any], fields: tuple[str, ...],
) -> tuple[dict[str, Any], tuple[SchemaValidationError, ...]]:
    if not fields:
        return arguments, ()
    payload = dict(arguments)
    errors = []
    for field in fields:
        value = payload.get(field)
        number = read_decimal_integer(value, max_digits=_MODEL_INTEGER_MAX_DIGITS)
        if number is not None:
            payload[field] = number
        elif isinstance(value, float) and value.is_integer():
            # JSON Schema treats integral floats as integers. The opted-in reader
            # accepts the integer representation and the explicit string form.
            errors.append(SchemaValidationError(
                "tool argument requires an integer", validator="type",
                validator_value="integer", instance=value, path=(field,),
            ))
    return payload, tuple(errors)


def _wire_payload(
    invocation: ModelActionInvocation,
    definition: ModelActionDefinition,
    *,
    prompts: PromptCatalog,
    reveal_invalid_action_field_names: bool,
) -> dict[str, Any]:
    payload, reading_errors = _read_tool_arguments(invocation.arguments, definition.model_integer_string_fields)
    errors = reading_errors + tuple(
        detail
        for error in validator_for(definition.input_schema)(definition.input_schema).iter_errors(payload)
        for detail in _wire_schema_error_details(error)
    )
    if errors:
        describe_path = partial(
            _field_path,
            declared_fields=_declared_field_names(definition.input_schema),
            reveal_invalid_action_field_names=reveal_invalid_action_field_names,
        )
        diagnostics: list[tuple[str, str]] = []
        repair_hints: list[str] = []
        required_diagnostics: set[tuple[str, str]] = set()
        for error in errors:
            location = tuple(error.absolute_path)
            locations = (
                tuple(location + (name,) for name in error.validator_value
                      if name not in error.instance)
                if error.validator == "required" and isinstance(error.instance, dict)
                else (location,)
            )
            for missing_location in locations:
                diagnostic = (
                    describe_path(missing_location),
                    f"schema_{error.validator}",
                )
                if error.validator == "required":
                    if diagnostic in required_diagnostics:
                        continue
                    required_diagnostics.add(diagnostic)
                diagnostics.append(diagnostic)
                if hint := _wire_type_repair(error, diagnostic[0], describe_path=describe_path, prompts=prompts):
                    repair_hints.append(hint)
        raise _payload_failure(
            action_name=invocation.name,
            definition=definition,
            reason="action payload does not match its declared wire schema",
            field_paths=tuple(path for path, _ in diagnostics),
            error_types=tuple(kind for _, kind in diagnostics),
            repair_hints=tuple(repair_hints),
        )
    return payload


ToolCallBinder = Callable[[ModelActionDefinition, dict[str, Any]], tuple[ModelToolBranch, dict[str, Any]]]


def _select_tool_branch(
    definition: ModelActionDefinition, payload: dict[str, Any],
) -> tuple[ModelToolBranch, ToolRequestCompiler | None]:
    branches = definition.tool_branches
    if len(branches) == 1 and branches[0].key == DIRECT_BRANCH and not branches[0].path_roots:
        return branches[0], None
    return select_file_source(definition, payload)


def bind_tool_call(
    definition: ModelActionDefinition, payload: dict[str, Any], *, prompts: PromptCatalog,
) -> tuple[ModelToolBranch, dict[str, Any]]:
    branch, compile_request = _select_tool_branch(definition, payload)
    return branch, compile_request(payload, prompts) if compile_request is not None else payload


ControlCallBinder = Callable[[ModelActionDefinition, str, dict[str, Any]], ControlToolCall]


@dataclass(frozen=True, slots=True)
class _InvalidNativeArguments:
    call_id: str
    name: str
    reason_code: StructuredOutputFailureCode


def pair_native_argument_failures(
    assistant: ModelAssistantMessage | None,
) -> tuple[ModelActionInvocation | _InvalidNativeArguments, ...]:
    """Retain identities from the sealed envelope when only arguments failed to parse."""
    if assistant is None:
        return ()
    calls: list[ModelActionInvocation | _InvalidNativeArguments] = []
    for call in assistant.payload.get("tool_calls") or ():
        function = call.get("function")
        if (call.get("type", "function") != "function" or not isinstance(function, dict)
                or not isinstance(function.get("name"), str)):
            return ()
        arguments = function.get("arguments", "{}")
        error: StructuredOutputFailureCode | None = None
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                error = "provider_action_arguments_invalid_json"
        if error is None and not isinstance(arguments, dict):
            error = "provider_action_arguments_not_object"
        try:
            identity = ModelActionInvocation(
                call_id=call["id"], name=function["name"], arguments=arguments if error is None else {},
            )
        except ValidationError:
            return ()
        calls.append(identity if error is None else _InvalidNativeArguments(identity.call_id, identity.name, error))
    return tuple(calls)


@dataclass(frozen=True, slots=True)
class DecodedToolBatch:
    calls: tuple[ToolCallProposal | ControlToolCall | DecisionFeedback, ...]

    @property
    def actions(self) -> tuple[ToolCallProposal, ...]:
        return tuple(call for call in self.calls if isinstance(call, ToolCallProposal))

    @property
    def control(self) -> ControlToolCall | None:
        return next((call for call in self.calls if isinstance(call, ControlToolCall)), None)


def decode_model_action_invocations(
    invocations: tuple[ModelActionInvocation | _InvalidNativeArguments, ...],
    definitions: tuple[ModelActionDefinition, ...],
    *,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
    reveal_invalid_action_field_names: bool = False,
    tool_binder: ToolCallBinder | None = None,
    control_binder: ControlCallBinder | None = None,
) -> DecodedToolBatch | AnswerResultInvocation:
    """Validate the envelope once, then bind calls against the original step."""
    if not invocations:
        raise StructuredOutputFailure(
            "agent_interaction_turn", "model returned no action invocation", reason_code="provider_action_missing",
        )
    by_name = _definition_map(definitions)
    if len({call.call_id for call in invocations}) != len(invocations):
        raise StructuredOutputFailure(
            "agent_interaction_turn", "model action invocations contain duplicate call IDs",
            reason_code="provider_action_call_id_duplicate",
        )
    declared = [by_name[call.name] for call in invocations if call.name in by_name]
    for definition in declared:
        if len(invocations) > 1 and (definition.kind == "answer_result"
                or definition.control is not None and definition.control.exclusive_submission):
            raise StructuredOutputFailure(
                "agent_interaction_turn", "exclusive operation was mixed with other calls",
                reason_code="provider_action_exclusive", action_name=definition.name, action_kind=definition.kind,
            )
    if sum(definition.control is not None for definition in declared) > 1:
        raise StructuredOutputFailure(
            "agent_interaction_turn", "a model step may contain at most one local control",
            reason_code="provider_action_multiple_controls",
        )

    bind = tool_binder if tool_binder is not None else partial(bind_tool_call, prompts=prompts)
    results = []
    failures = []
    independent_reads = True
    for invocation in invocations:
        definition = by_name.get(invocation.name)
        try:
            if isinstance(invocation, _InvalidNativeArguments):
                raise StructuredOutputFailure(
                    "agent_interaction_turn", "model action arguments are not a JSON object",
                    reason_code=invocation.reason_code, action_name=invocation.name,
                )
            if definition is None:
                raise StructuredOutputFailure(
                    "agent_interaction_turn", f"unknown model action {invocation.name!r}",
                    reason_code="provider_action_unknown", action_name=invocation.name,
                )
            payload = _wire_payload(
                invocation, definition, prompts=prompts,
                reveal_invalid_action_field_names=reveal_invalid_action_field_names,
            )
            if definition.kind == "answer_result":
                return AnswerResultInvocation(call_id=invocation.call_id,
                    operation=definition.target_name, arguments=payload)
            result, independent = _bind_decoded_call(
                invocation, definition, payload, bind=bind, bind_control=control_binder,
                reveal_invalid_action_field_names=reveal_invalid_action_field_names,
            )
            results.append(result)
            independent_reads &= independent
        except StructuredOutputFailure as failure:
            failures.append(failure)
            independent_reads &= (isinstance(invocation, ModelActionInvocation)
                                  and definition is not None and _independent_read_failure(definition, invocation, failure))
            results.append(provider_action_feedback(
                failure, (invocation,) if isinstance(invocation, ModelActionInvocation) else (),
                prompts=prompts, available_actions=tuple(by_name),
                rejected_call_id=invocation.call_id,
            ))

    batch = DecodedToolBatch(tuple(results))
    if len(invocations) > 1 and failures and not (
        batch.control is not None and batch.control.review_in_order or independent_reads and batch.actions
    ):
        raise failures[0]
    return batch


def _independent_read(branch: ModelToolBranch) -> bool:
    return branch.read_only and branch.safely_retryable and branch.planning_safe


def _independent_read_failure(definition, invocation, failure: StructuredOutputFailure) -> bool:
    if failure.reason_code != "provider_action_tool_payload_invalid" or not definition.tool_branches:
        return False
    try:
        branch, _ = _select_tool_branch(definition, invocation.arguments)
    except ValueError:
        return all(map(_independent_read, definition.tool_branches))
    return _independent_read(branch)


def _bind_decoded_call(
    invocation: ModelActionInvocation, definition: ModelActionDefinition, payload: dict[str, Any], *,
    bind: ToolCallBinder, bind_control: ControlCallBinder | None, reveal_invalid_action_field_names: bool,
) -> tuple[ControlToolCall | ToolCallProposal, bool]:
    try:
        if definition.control is not None:
            if bind_control is None:
                raise ValueError("Original Conversation control binding is unavailable")
            return bind_control(definition, invocation.call_id, payload), False
        if definition.kind != "tool":
            raise StructuredOutputFailure(
                "agent_interaction_turn", f"unsupported model action kind {definition.kind!r}",
                reason_code="provider_action_definition_invalid",
            )
        branch, arguments = bind(definition, payload)
        return ToolCallProposal(
            action_id=invocation.call_id, tool_name=branch.target_name, arguments=arguments,
            binding=branch.binding, concurrency=branch.concurrency, deduplicate=branch.deduplicate,
            read_only=branch.read_only, planning_safe=branch.planning_safe, handler_key=branch.handler_key,
        ), _independent_read(branch)
    except ValidationError as exc:
        field_paths, error_types = _validation_diagnostics(
            exc, definition=definition, prefix=(),
            reveal_invalid_action_field_names=reveal_invalid_action_field_names,
        )
        raise _payload_failure(
            action_name=invocation.name, definition=definition,
            reason="invalid action payload", field_paths=field_paths, error_types=error_types,
        ) from None
    except ValueError as exc:
        if definition.control is not None:
            raise StructuredOutputFailure(
                "agent_interaction_turn", str(exc), action_name=invocation.name, action_kind=definition.kind,
                reason_code="provider_action_definition_invalid",
            ) from None
        raise _payload_failure(
            action_name=invocation.name, definition=definition, reason=str(exc),
            field_paths=("file_path",), error_types=("binding",),
        ) from None


def provider_action_feedback(
    error: StructuredOutputFailure, invocations: tuple[ModelActionInvocation, ...], *, prompts: PromptCatalog,
    available_actions: tuple[str, ...],
    rejected_call_id: str | None = None,
) -> DecisionFeedback:
    message = prompts.get("conversation.action_protocol_rejected" if rejected_call_id is None
                          else "conversation.tool_arguments_rejected").template
    repair = prompts.get("conversation.action_protocol_repair").template
    if error.reason_code == "provider_action_exclusive":
        message = prompts.get("conversation.action_exclusive_rejected").template
        repair = prompts.render("conversation.action_exclusive_repair", action_name=error.action_name)
    elif error.reason_code == "provider_action_unknown" and error.action_name:
        message = prompts.render("conversation.action_unavailable", action_name=error.action_name)
        if available_actions:
            repair = prompts.render("conversation.action_available_repair", actions=", ".join(available_actions))
    elif error.reason_code == "provider_action_clarification_payload_invalid":
        repair = prompts.get("conversation.clarification.repair").template
    if error.repair_hints:
        remaining_repair = (repair,) if len(error.repair_hints) < len(error.field_paths) else ()
        repair = "\n".join((*error.repair_hints, *remaining_repair))
    return DecisionFeedback(
        action_id=rejected_call_id if rejected_call_id is not None else "provider_action_protocol",
        action_name=error.action_name or "provider_action_protocol",
        reason_code=error.reason_code,
        action_diagnostics=tuple(
            ActionProtocolDiagnostic(field_path=path, error_type=kind)
            for path, kind in zip(error.field_paths, error.error_types, strict=True)
        ),
        rejected_action_invocations=invocations,
        message=message,
        repairable_fields=("action_calls",),
        immutable_fields=("messages", "inputs"),
        required_repair=repair,
    )
