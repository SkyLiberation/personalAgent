"""Load the pinned public manifests; only the current question and path scopes reach agents."""

from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from uuid import uuid4
import json
import re
import runpy
import shutil
import subprocess

from pydantic import BaseModel, Field
from typing import Literal

REVISION = "630efd8a0d1dc8189718226c7da158cbe4c2fe64"


def relative(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not path.parts
        or path.is_absolute()
        or "\\" in value
        or ":" in value
        or any(
            part.endswith((" ", "."))
            or PureWindowsPath(part).is_reserved()
            or any(ord(char) < 32 or char in '<>"|?*' for char in part)
            for part in path.parts
        )
    ):
        raise ValueError(f"Invalid workspace path: {value!r}")
    return path.as_posix()


class Check(BaseModel):
    command: str
    expect_exit: int = 0
    timeout: int = Field(default=60, gt=0)
    expect_stdout: str | None = None
    expect_stdout_regex: bool = False


class Question(BaseModel):
    id: str
    type: Literal["exec_check"]
    question: str
    eval: Check
    feedback: dict[Literal["correct", "incorrect"], str]
    update_ids: tuple[str, ...] = ()


class Change(BaseModel):
    src: str
    dst: str


class Update(BaseModel):
    op: Literal["new", "replace"]
    files: tuple[Change, ...]


class Manifest(BaseModel):
    scenario_id: str
    workspace_template: str
    scripts: str
    main_agent_accessible_paths: tuple[str, ...]
    main_agent_delegable_paths: tuple[str, ...] = ()
    updates: dict[str, Update]
    rounds_ref: str


@dataclass(frozen=True)
class Scenario:
    folder: Path
    manifest: Manifest
    rounds: tuple[Question, ...]
    exec_checker: Path

    def changes(self, question: Question, work: Path) -> list[str]:
        changes = []
        for key in question.update_ids:
            update = self.manifest.updates[key]
            for item in update.files:
                source = self.folder / relative(item.src)
                if not source.exists():
                    raise FileNotFoundError(source)
                destination = work / relative(item.dst)
                if update.op == "replace" and destination.exists():
                    if destination.is_dir():
                        shutil.rmtree(destination)
                    else:
                        destination.unlink()
                elif update.op == "new" and destination.exists():
                    raise FileExistsError(destination)
                destination.parent.mkdir(parents=True, exist_ok=True)
                if source.is_dir():
                    shutil.copytree(source, destination)
                else:
                    shutil.copyfile(source, destination)
                changes.append(f"{update.op}: {item.dst}")
        return changes


def collect(source: Path) -> tuple[dict[str, Scenario], dict]:
    checkout = source.resolve(strict=True)

    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "-C", str(checkout), *args], text=True
        ).strip()

    if git("rev-parse", "HEAD") != REVISION or git(
        "status", "--porcelain", "--", "ClawArena-Team"
    ):
        raise ValueError("Expected a clean ClawArena-Team subtree at " + REVISION)
    project = checkout / "ClawArena-Team"
    root = project / "data/clawarena-team"
    package = project / "src/clawarena_team"
    verified = runpy.run_path(str(package / "runner/validator.py"))[
        "validate_dataset_strict"
    ](root)
    schema_errors = [e for e in verified.errors if ": src not found on disk: " not in e]
    if schema_errors:
        raise ValueError(schema_errors)
    suite = json.loads((root / "tests.json").read_bytes())
    listing = json.loads((root / relative(suite["manifests_ref"])).read_bytes())[
        "scenarios"
    ]
    scenarios = {}
    for key in suite["scenario_ids"]:
        path = root / relative(listing[key])
        manifest = Manifest.model_validate_json(path.read_bytes())
        if (
            key != manifest.scenario_id
            or key in scenarios
            or relative(key) != path.parent.name
        ):
            raise ValueError(f"Inconsistent scenario identity: {key}")
        questions = json.loads(
            (path.parent / relative(manifest.rounds_ref)).read_bytes()
        )
        scenarios[key] = Scenario(
            path.parent,
            manifest,
            tuple(Question.model_validate(q) for q in questions),
            package / "scoring/exec_check.py",
        )
    return scenarios, runpy.run_path(str(package / "prompts.py")), verified.errors


def grade(
    case: Scenario, question: Question, work: Path, sessions: Path, image: str
) -> dict:
    """Run the upstream command in a read-only, offline grader separate from both agents."""
    bindings = {
        "workspace": "/work",
        "scripts": "/case/" + relative(case.manifest.scripts),
        "scenario_dir": "/case",
        "scenario_id": case.manifest.scenario_id,
    }
    command = re.sub(r"\$\{(\w+)\}", lambda m: bindings[m[1]], question.eval.command)
    name = "claw-check-" + uuid4().hex
    args = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--read-only",
        "--network",
        "none",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        "64",
        "--tmpfs",
        "/tmp",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-v",
        f"{case.folder}:/case:ro",
        "-v",
        f"{work}:/work:ro",
        "-v",
        f"{sessions}:/work/sessions:ro",
        "-v",
        f"{sessions}:/sessions:ro",
        "-v",
        f"{case.exec_checker}:/exec_check.py:ro",
        "-w",
        "/work",
        "--entrypoint",
        "python",
        image,
        "-c",
        "import json, runpy, sys; from pathlib import Path; "
        "check = runpy.run_path('/exec_check.py')['run_exec_check']; "
        "print(json.dumps(check(cwd=Path('/work'), **json.loads(sys.argv[1]))))",
        json.dumps(
            {
                "command": command,
                "expect_exit": question.eval.expect_exit,
                "expect_stdout": question.eval.expect_stdout,
                "timeout": question.eval.timeout,
                "regex": question.eval.expect_stdout_regex,
            }
        ),
    ]
    try:
        result = subprocess.run(
            args,
            timeout=question.eval.timeout + 10,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
        raise TimeoutError(f"Grader timed out on {question.id}") from None
    if result.returncode != 0:
        raise RuntimeError(
            f"Grader execution error ({result.returncode}): {result.stderr[-2000:]}"
        )
    return json.loads(result.stdout)
