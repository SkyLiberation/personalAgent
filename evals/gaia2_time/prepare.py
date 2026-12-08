"""Prepare the pinned Gaia2 Time scenario and its isolated ARE interpreter."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ARE_REVISION = "a9fd2edccb4bc7e22fbf45c8482a5fef30a2a5a4"
DATA_REVISION = "78ea3bdbdeec2bdcd6afa5420915d8a22f23ed99"
DATA_SHA256 = "4642061f6f5e67e3853cec9bf7879eac19e073306131245af84da9a0cf817e16"
CASE = "scenario_universe_25_wyzxe2"
ROW = "0785_w02mmcmvlwc4k4ux92p5asxj1zg2xwst"
PUBLIC_APPS = {"Messages", "Calendar", "Cabs", "Contacts"}
SUPPORT_APPS = {"InternalContacts", "AgentUserInterface", "City"}


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def interpreter(cache: Path) -> Path:
    return cache / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def write_json(path: Path, value) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def prepare(cache: Path) -> Path:
    import pyarrow.parquet as parquet

    cache = cache.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    source = cache / "are"
    if not source.exists():
        subprocess.run(["git", "init", str(source)], check=True)
        upstream = "https://github.com/facebookresearch/meta-agents-research-environments.git"
        subprocess.run(["git", "-C", str(source), "fetch", "--depth=1", upstream, ARE_REVISION], check=True)
        subprocess.run(["git", "-C", str(source), "checkout", "--detach", "FETCH_HEAD"], check=True)
    revision = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    changed = subprocess.check_output(["git", "-C", str(source), "status", "--porcelain", "--untracked-files=no"], text=True)
    if revision != ARE_REVISION or changed:
        raise ValueError("ARE checkout differs from the frozen revision")
    data = cache / "time.parquet"
    if not data.exists():
        url = f"https://huggingface.co/datasets/meta-agents-research-environments/gaia2/resolve/{DATA_REVISION}/time/validation-00000-of-00001.parquet"
        temp = data.with_suffix(".download")
        with urllib.request.urlopen(url, timeout=90) as response, temp.open("wb") as output:
            shutil.copyfileobj(response, output)
        if sha256(temp) != DATA_SHA256:
            raise ValueError("Gaia2 Time download checksum mismatch")
        temp.replace(data)
    if sha256(data) != DATA_SHA256:
        raise ValueError("Gaia2 Time parquet checksum mismatch")
    rows = parquet.read_table(data, filters=[("scenario_id", "=", CASE)]).to_pylist()
    if len(rows) != 1 or rows[0]["id"] != ROW or rows[0]["split"] != "validation":
        raise ValueError("Selected row differs from the frozen validation sample")
    source_case = cache / f"{CASE}.json"
    source_case.write_bytes(rows[0]["data"].encode("utf-8"))
    scenario = json.loads(source_case.read_bytes())
    public_events = [e for e in scenario["events"] if e["class_name"] != "OracleEvent"]
    if len(public_events) != 1 or public_events[0]["action"]["function"] != "send_message_to_agent":
        raise ValueError("The selected scenario requires a different ingress adapter")
    public = {
        "version": scenario["version"],
        "metadata": scenario["metadata"],
        "apps": [a for a in scenario["apps"] if a["name"] in PUBLIC_APPS | SUPPORT_APPS],
        "events": public_events,
    }
    write_json(cache / "public.json", public)
    python = interpreter(cache)
    if not python.exists():
        subprocess.run(["uv", "venv", str(cache / "venv"), "--python", sys.executable], check=True)
    subprocess.run(["uv", "pip", "install", "--python", str(python), "-e", str(source)], check=True)
    write_json(cache / "prepared.json", {
        "revision": revision, "dataset_revision": DATA_REVISION, "parquet_sha256": DATA_SHA256,
        "scenario_id": CASE, "row_id": ROW, "source_sha256": sha256(source_case),
        "public_sha256": sha256(cache / "public.json"),
        "packages": subprocess.check_output(["uv", "pip", "freeze", "--python", str(python)], text=True).splitlines(),
    })
    return cache


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    prepare(parser.parse_args().cache)
