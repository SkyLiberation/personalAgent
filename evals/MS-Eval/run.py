"""Run one agent on the pinned MS-Eval sample, including a single selected task."""

import argparse
from pathlib import Path
import subprocess

from . import batch
from .gym import BATCH_IMAGE, FRESH_IMAGE, REMAINING_IMAGE
from .presets import NATIVE_IMAGE
from .runtime import CASE


SUITE_REVISION = "4c1bbd3dc0d736623bba563e56cfd8666f85daac"
GYM_REVISION = "872ebef73f170a565136d4521ddb02b41872362e"
ARMS = ("personal", "deepseek", "deepagents")


def source(upstream: Path) -> tuple[Path, Path]:
    gym = upstream / "toolathlon_gym"
    for repo, expected in ((upstream, SUITE_REVISION), (gym, GYM_REVISION)):
        revision = subprocess.check_output(("git", "-C", str(repo), "rev-parse", "HEAD"), text=True).strip()
        diff = subprocess.check_output(("git", "-C", str(repo), "diff", "--name-only", "HEAD", "--", "."))
        if revision != expected or diff:
            raise ValueError(f"Expected pinned clean upstream {expected} in {repo}")
    return gym, gym / "tasks/finalpool" / CASE


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--collect", action="store_true")
    modes.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--model-env", type=Path, default=Path(".env"))
    parser.add_argument("--cohort", choices=("original", "fresh", "remaining"), default="original")
    parser.add_argument("--task-image")
    parser.add_argument("--case", action="append")
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3, 4))
    parser.add_argument("--agent-image", default=NATIVE_IMAGE)
    parser.add_argument("--no-budget", action="store_true", help="Omit the budget plugin for personalAgent")
    parser.add_argument("--agent", choices=ARMS, default="deepseek")
    parser.add_argument("--deepagents-python", type=Path)
    args = parser.parse_args()
    if args.task_image is None:
        args.task_image = {"original": BATCH_IMAGE, "fresh": FRESH_IMAGE, "remaining": REMAINING_IMAGE}[args.cohort]
    if args.agent == "deepagents":
        if not args.deepagents_python or not args.deepagents_python.is_file():
            parser.error("Deep Agents requires --deepagents-python")
        if args.jobs not in (None, 1):
            parser.error("Run Deep Agents with --jobs 1")
        args.jobs = 1
    elif args.deepagents_python:
        parser.error("--deepagents-python requires --agent deepagents")
    if args.no_budget and args.agent != "personal":
        parser.error("--no-budget is only available for personalAgent")
    if args.jobs is None:
        args.jobs = 4 if args.agent == "personal" else 3
    if args.agent == "deepseek" and args.jobs > 3:
        parser.error("DSH allows at most three tasks")
    gym, _ = source(args.upstream.resolve())
    return batch.run(args, gym, {"ms_eval_revision": SUITE_REVISION, "gym_revision": GYM_REVISION})


if __name__ == "__main__":
    raise SystemExit(main())
