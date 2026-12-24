"""Project the role assignment fields and per-preset tool choices for one model step."""

import json
from collections.abc import Mapping
from copy import deepcopy

from personal_agent.application.conversation.models import EffectiveToolCapability
from personal_agent.application.workspace.files import WORKSPACE_WRITE
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.plugins.subagent.subagent.contracts import ChildRole

from ..delegation.start import ScopedStartAgent, StartAgent


class StartRoleAgent(StartAgent, ChildRole):
    pass


class ScopedStartRoleAgent(ScopedStartAgent, StartRoleAgent):
    pass


def project_assignment(
    tool: EffectiveToolCapability,
    candidates: Mapping[str, tuple[str, ...]],
    prompts: PromptCatalog,
) -> EffectiveToolCapability:
    allowed_by_tool: dict[str, list[str]] = {}
    for profile, names in candidates.items():
        for name in names:
            allowed_by_tool.setdefault(name, []).append(profile)

    schema = deepcopy(tool.input_schema)
    fields = schema["properties"]
    for field in ("profile", "persona", "task", "tools"):
        fields[field]["description"] = prompts.render(f"conversation.role.{field}")

    selection = fields["tools"]
    if WORKSPACE_WRITE in allowed_by_tool:
        selection["description"] += " " + prompts.render("conversation.role.write")
    selection["uniqueItems"] = True
    if allowed_by_tool:
        selection["items"]["enum"] = sorted(allowed_by_tool)
        restricted = {name: profiles for name, profiles in allowed_by_tool.items() if len(profiles) < len(candidates)}
        if restricted:
            selection["description"] += " " + prompts.render(
                "conversation.role.restrictions",
                restrictions=json.dumps(restricted, ensure_ascii=False, sort_keys=True),
            )
    else:
        selection["maxItems"] = 0
    return tool.model_copy(update={"input_schema": schema})
