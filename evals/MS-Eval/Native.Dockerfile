FROM personal-agent-swarmbench-sdk:0.2.3-alpha.4 AS harness
FROM personal-agent-conversation-linux:local
USER root
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
       acl ca-certificates curl git xz-utils rsync procps poppler-utils qpdf \
       fonts-liberation fonts-noto-cjk zip unzip file tree \
    && rm -rf /var/lib/apt/lists/*

# The Web process uses its absolute interpreter path. Only script commands use the Gym environment.
COPY --from=locks /reference.json /requirements/harness.txt /opt/ms-eval/
ENV UV_PYTHON_INSTALL_DIR=/opt/uv_python_cache
RUN --mount=type=cache,target=/root/.cache/uv python - <<'PY'
import hashlib
import json
from pathlib import Path
from subprocess import check_call

root = Path("/opt/ms-eval")
ref = json.loads((root / "reference.json").read_text())["environments"]["harness"]
lock = root / "harness.txt"
# The pinned digest uses LF, including when Docker receives a Windows checkout.
if hashlib.sha256(lock.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != ref["requirements_sha256"]:
    raise ValueError("MS-Eval Harness dependency lock mismatch")
check_call(["uv", "venv", "--python", ref["python"], "/opt/venv"])
check_call(["uv", "pip", "install", "--python", "/opt/venv/bin/python", "--no-deps", "-r", lock])
check_call(["uv", "pip", "check", "--python", "/opt/venv/bin/python"])
PY
ENV PATH=/opt/venv/bin:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin \
    PYTHON_BIN=/opt/venv/bin/python3 UV_OFFLINE=true UV_NO_SYNC=true
COPY --from=harness /usr/local/bin/node /usr/local/bin/node
COPY --from=harness /opt/dsh /opt/dsh
RUN chown 65534:65534 /private/data && bwrap --version && bash --version && python --version
USER 65534:65534
RUN python - <<'PY'
import json
import platform
from importlib.metadata import version
from pathlib import Path
import docx, openpyxl, pdfplumber, pptx, pypdf, xlsxwriter

root = Path("/opt/ms-eval")
ref = json.loads((root / "reference.json").read_text())["environments"]["harness"]
assert platform.python_version() == ref["python"]
for line in (root / "harness.txt").read_text().splitlines():
    if line and not line.startswith("#"):
        name, expected = line.split("==")
        assert version(name) == expected, name
PY
