"""Stage and publish the frozen inputs of a Bash command."""

from __future__ import annotations

from hashlib import file_digest
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from personal_agent.application.bash_execution.models import (
    BashExecutionCommand, BashInputIdentity,
)

if TYPE_CHECKING:
    from personal_agent.application.bash_execution.ports import BashInputLocator

_VerifiedInput = tuple[BashInputIdentity, int, int, int, int]


def stage_inputs(
    directory: Path, command: BashExecutionCommand, locate_input: BashInputLocator, *,
    verified_inputs: dict[str, _VerifiedInput] | None = None,
) -> None:
    directory.mkdir(mode=0o700)
    for identity in (command.program, *command.inputs):
        path = directory / identity.name
        path.parent.mkdir(parents=True, exist_ok=True)
        os.link(locate_input(identity), path)
        signature = _input_signature(identity, path.stat())
        if signature[-1] != identity.size_bytes:
            raise ValueError("Bash input size differs from the accepted command")
        previous = verified_inputs.get(identity.name) if verified_inputs is not None else None
        if previous != signature:
            with path.open("rb") as stream:
                digest = file_digest(stream, "sha256").hexdigest()
            if digest != identity.content_digest or signature != _input_signature(identity, path.stat()):
                raise ValueError("Bash input bytes differ from the accepted command")
            if verified_inputs is not None and identity is not command.program:
                verified_inputs[identity.name] = signature


def _input_signature(identity: BashInputIdentity, stat: os.stat_result) -> _VerifiedInput:
    return identity, stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size


def publish_task_inputs(directory: Path, staged: Path, command: BashExecutionCommand) -> None:
    """Publish verified bytes under the stable read-only mount of this task."""
    directory.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(dir=staged.parent) as temporary:
        link = Path(temporary) / "input"
        for identity in (command.program, *command.inputs):
            source = staged / identity.name
            destination = directory / identity.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.is_file() and destination.samefile(source):
                continue
            os.link(source, link)
            link.replace(destination)


