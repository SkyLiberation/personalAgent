"""在独立解释器加载指定 checkout 的官方 Docker 评分器。"""

import json
from pathlib import Path
import sys


def main():
    source, out = (Path(p).resolve() for p in sys.argv[1:3])
    sys.path.insert(0, str(source / "src"))
    from cooperbench.eval.sandbox import run_patch_test

    case = json.loads((out / "case.json").read_bytes())
    patch = out / "candidate.patch"
    scores = {}
    for feature in case["features"]:
        result = run_patch_test(case["repo"], case["task"], feature, agent_patch=patch,
                                backend="docker", dataset_dir=source / "dataset")
        scores[str(feature)] = result
        (out / "grade.json").write_text(json.dumps(scores, ensure_ascii=False, indent=2), encoding="utf-8")
        if result.get("error") and result["error"] != "Agent patch is empty":
            raise RuntimeError(result["error"])


if __name__ == "__main__":
    main()
