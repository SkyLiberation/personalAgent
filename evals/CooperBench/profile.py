"""Fixed limits for both native hosts across the upstream catalog."""

import os

from evals.mcp_harness_profile import OUTPUT_LIMIT, RunBudget

SCALE = int(os.environ.get("COOPERBENCH_BUDGET_SCALE", "1"))
if SCALE < 1:
    raise ValueError("COOPERBENCH_BUDGET_SCALE must be a positive integer")
ROOT = RunBudget(max_model_steps=64 * SCALE, max_total_tokens=1_600_000 * SCALE)
MEMBER = RunBudget(max_model_steps=16 * SCALE, max_total_tokens=400_000 * SCALE)
TIMEOUT = 1200 * SCALE
ACTIVE_MEMBERS = 4
ACTIVATIONS = 64


def limits(*, personal: bool):
    if not personal:
        return {"output_tokens": OUTPUT_LIMIT, "timeout_seconds": TIMEOUT}
    return {"team": ROOT.model_dump(), "member": MEMBER.model_dump(), "active_members": ACTIVE_MEMBERS,
            "activations": ACTIVATIONS, "accounting": "reserve_member_allowance_then_charge_actual",
            "output_tokens": OUTPUT_LIMIT, "timeout_seconds": TIMEOUT}
