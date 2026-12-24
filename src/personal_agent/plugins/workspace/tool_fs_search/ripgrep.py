"""Run the distribution's ripgrep on stdin, without a shell or filesystem search."""
from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from importlib.metadata import PackageNotFoundError, files
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading

from pydantic import BaseModel, Field

from personal_agent.application.conversation.file_search import Utf8Match
from personal_agent.kernel.prompt_registry import PromptCatalog


class SearchConfig(BaseModel, frozen=True, extra="forbid"):
    timeout_ms: int = Field(default=30_000, strict=True, gt=0, le=2**31 - 1)
    raw_output_max_bytes: int = Field(default=20_000_000, strict=True, gt=0)


@cache
def packaged_ripgrep() -> Path:
    """Resolve the wheel's script via RECORD, even when its scripts directory is off PATH."""
    name = "rg.exe" if os.name == "nt" else "rg"
    scripts = [entry for entry in files("ripgrep-bin") or () if entry.name == name]
    if len(scripts) != 1:
        raise FileNotFoundError("Expected one ripgrep-bin executable")
    binary = Path(scripts[0].locate()).resolve(strict=True)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise PermissionError(binary)
    return binary


@dataclass(frozen=True, slots=True)
class Ripgrep:
    config: SearchConfig
    prompts: PromptCatalog

    def find(self, text: str, *, keyword: str, regex: bool) -> tuple[Utf8Match, ...]:
        output = self._run_ripgrep(text, keyword=keyword, regex=regex)
        matches = []
        for line in output.splitlines():
            event = json.loads(line)
            if event["type"] != "match":
                continue
            data = event["data"]
            for submatch in data["submatches"]:
                matches.append(Utf8Match(start_byte=data["absolute_offset"] + submatch["start"],
                                         end_byte=data["absolute_offset"] + submatch["end"]))
        return tuple(matches)

    def _run_ripgrep(self, text: str, *, keyword: str, regex: bool) -> bytearray:
        try:
            binary = packaged_ripgrep()
        except (PackageNotFoundError, OSError) as error:
            raise RuntimeError(self.prompts.render("artifact_search.engine_missing")) from error
        args = [str(binary), "--no-config", "--json", "--text", "--multiline", "--ignore-case"]
        if not regex:
            args.append("--fixed-strings")
        args.extend(["--regexp", keyword, "--", "-"])
        expired = threading.Event()
        output = bytearray()
        # Anonymous temporary descriptors: no model-controlled path or retained projection.
        with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as errors:
            source.write(text.encode("utf-8"))
            source.seek(0)
            with subprocess.Popen(args, stdin=source, stdout=subprocess.PIPE, stderr=errors,
                                  shell=False, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0) as process:
                def expire():
                    expired.set()
                    process.kill()
                timer = threading.Timer(self.config.timeout_ms / 1000, expire)
                timer.start()
                try:
                    while chunk := process.stdout.read1(65536):
                        output.extend(chunk)
                        if len(output) > self.config.raw_output_max_bytes:
                            raise RuntimeError(self.prompts.render("artifact_search.output_limit"))
                    code = process.wait()
                    if expired.is_set():
                        raise TimeoutError(self.prompts.render("artifact_search.timeout"))
                    if code not in (0, 1):
                        errors.seek(0)
                        detail = errors.read(4096).decode("utf-8", errors="replace")
                        raise ValueError(self.prompts.render("artifact_search.failed") + detail)
                finally:
                    timer.cancel()
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                    timer.join()
        return output
