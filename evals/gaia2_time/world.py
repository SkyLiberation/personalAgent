"""Trusted controller for a scoped Gaia2 MCP world and separate post-run scoring."""

import json
import os
import subprocess
import time
from pathlib import Path

from .prepare import CASE, interpreter, sha256

REPO = Path(__file__).resolve().parents[2]


def _json(path: Path):
    return json.loads(path.read_bytes())


def _runtime_env() -> dict[str, str]:
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "HOME", "TMP", "TEMP",
               "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "LANG", "SSL_CERT_FILE"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update({"PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1",
                "LITELLM_LOCAL_MODEL_COST_MAP": "True", "DO_NOT_TRACK": "1"})
    return env


class World:
    def __init__(self, cache: Path, output: Path):
        self.cache = Path(cache).resolve()
        self.output = Path(output).resolve()
        self.process: subprocess.Popen | None = None
        self.poll_count = 0

    def __enter__(self):
        public = self.cache / "public.json"
        if sha256(public) != _json(self.cache / "prepared.json")["public_sha256"]:
            raise ValueError("Public world data changed after preparation")
        self.output.mkdir(parents=True, exist_ok=False)
        with (self.output / "world.log").open("wb") as log:
            self.process = subprocess.Popen(
                [str(interpreter(self.cache)), "-m", "evals.gaia2_time.serve", str(public), str(self.output)],
                cwd=REPO, env=_runtime_env(), stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
            )
        try:
            ready = self._wait("ready.json", timeout=120)
            self.url = ready["url"]
            self.prompt = ready["prompt"]
            self.tools = _json(self.output / "tools.json")
        except BaseException:
            self._close()
            raise
        return self

    def _wait(self, name, timeout=30):
        deadline = time.monotonic() + timeout
        path = self.output / name
        while not path.is_file():
            if self.process.poll() is not None:
                raise RuntimeError(f"World exited with {self.process.returncode}; see {self.output / 'world.log'}")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"World did not create {name} in {timeout}s")
            time.sleep(0.05)
        return _json(path)

    def _send(self, command: str):
        if self.process is None or self.process.stdin is None:
            raise RuntimeError("World is not running")
        self.process.stdin.write((command + "\n").encode("ascii"))
        self.process.stdin.flush()

    def start(self):
        if (self.output / "started.json").exists():
            raise RuntimeError("World already started")
        self._send("start")
        return self._wait("started.json")

    def poll(self):
        self.poll_count += 1
        self._send(f"poll {self.poll_count}")
        path = self.output / f"poll-{self.poll_count}.json"
        messages = self._wait(path.name)
        path.unlink()
        return messages

    def seal(self) -> Path:
        path = self.output / "seal.json"
        if not path.exists():
            self._send("seal")
            self._wait(path.name)
        return path

    def _close(self):
        if self.process is not None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=35)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                self.process.wait(timeout=10)

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.process.poll() is None:
                self.seal()
            elif exc_type is None and not (self.output / "seal.json").exists():
                raise RuntimeError("World exited before sealing")
        finally:
            self._close()


def grade(cache: Path, world_output: Path, *, model: str, provider: str,
          endpoint: str | None = None, api_key_env: str | None = None, output: Path) -> dict:
    from .prepare import write_json

    cache, world_output, output = (Path(p).resolve() for p in (cache, world_output, output))
    source = cache / f"{CASE}.json"
    prepared = _json(cache / "prepared.json")
    seal = _json(world_output / "seal.json")
    if (not seal["started"] or sha256(source) != prepared["source_sha256"]
            or seal["public_sha256"] != prepared["public_sha256"]
            or sha256(world_output / "events.json") != seal["events_sha256"]):
        raise ValueError("Cannot grade an unstarted world or changed material")
    if output == world_output or output.is_relative_to(world_output):
        raise ValueError("Store the judgment outside the sealed world")
    output.mkdir(parents=True, exist_ok=False)
    env = _runtime_env()
    if api_key_env and os.environ.get(api_key_env):
        env["GAIA2_JUDGE_KEY"] = os.environ[api_key_env]
    command = [str(interpreter(cache)), "-m", "evals.gaia2_time.score", str(source),
               str(world_output), str(output), "--model", model, "--provider", provider]
    if endpoint:
        command.extend(["--endpoint", endpoint])
    with (output / "judge.log").open("wb") as log:
        process = subprocess.run(command, cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT)
    result = output / "grade.json"
    if process.returncode or not result.exists():
        write_json(result, {"status": "unavailable", "model": model, "provider": provider,
                            "reason": f"Judge process exited {process.returncode}; see judge.log"})
    return _json(result)
