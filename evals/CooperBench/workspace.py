"""在断网的官方任务容器中执行工作区操作，封存共享代码树。"""

from contextlib import contextmanager
from dataclasses import dataclass
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import subprocess
from threading import Thread
from uuid import uuid4


def docker(*args, timeout=90):
    return subprocess.run(
        ["docker", *args], capture_output=True, check=True, timeout=timeout
    ).stdout


@dataclass(frozen=True)
class Workspace:
    container: str
    tree: str
    commit: str
    image: str

    def patch(self, path: Path):
        tree = docker("exec", self.container, "sh", "-ec", "git add -A && git write-tree").decode().strip()
        path.write_bytes(docker("exec", self.container, "git", "diff", "--binary", self.tree, tree))
        return tree


@contextmanager
def workspace(image: str):
    inspect = ["image", "inspect", "--format", "{{.Id}}", image]
    try:
        image_id = docker(*inspect)
    except subprocess.CalledProcessError:
        docker("pull", image, timeout=1200)
        image_id = docker(*inspect)
    name = "cb-work-" + uuid4().hex
    docker("run", "-d", "--name", name, "--network", "none", "--cap-drop", "ALL",
           "--security-opt", "no-new-privileges", "--pids-limit", "256", "--memory", "4g",
           "--entrypoint", "sh", "-w", "/workspace/repo", image_id.decode().strip(),
           "-c", "exec sleep 86400")
    try:
        # Preserve built dependencies but expose only the checked-out revision's Git objects.
        init = """
set -eu
test "$(pwd)" = /workspace/repo
git rev-parse HEAD
git rev-parse HEAD^{tree}
git ls-files -z > /tmp/cb-tracked
rm -rf .git
rm -f /usr/local/bin/runner.sh
git init -q
git config user.name team
git config user.email team@localhost
git -c core.autocrlf=false add -f --pathspec-from-file=/tmp/cb-tracked --pathspec-file-nul
git commit -qm baseline
git rev-parse HEAD^{tree}
rm /tmp/cb-tracked
test ! -e /patches/tests.patch
test -z "$(git remote)"
"""
        commit, original, baseline = docker("exec", name, "sh", "-ec", init, timeout=180).decode().splitlines()
        if baseline != original:
            raise ValueError("任务镜像的工作树与基准提交不一致")
        yield Workspace(name, baseline, commit, image_id.decode().strip())
    finally:
        docker("rm", "-f", name)


@contextmanager
def shell_endpoint(work: Workspace):
    token = secrets.token_urlsafe(32)

    class Shell(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/shell" or not secrets.compare_digest(
                self.headers.get("Authorization", ""), "Bearer " + token
            ):
                self.send_error(403)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 512_000:
                self.send_error(413)
                return
            command = json.loads(self.rfile.read(length))["command"]
            if not isinstance(command, str):
                self.send_error(400)
                return
            result = subprocess.run(
                ["docker", "exec", work.container, "timeout", "75", "sh", "-c", command],
                capture_output=True, timeout=85,
            )
            result_data = {"exit_code": result.returncode}
            for key, data in (("stdout", result.stdout), ("stderr", result.stderr)):
                result_data[key] = data[:32000].decode(errors="replace")
                result_data[key + "_bytes"] = len(data)
            body = json.dumps(result_data).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Shell) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://host.docker.internal:{server.server_port}/shell", token
        finally:
            server.shutdown()
            thread.join()
