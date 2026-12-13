"""读取同一上游版本的功能组、原题和任务镜像身份。"""

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

REVISION = "63b9d44d9f39a02fccf5bf0052db48a917a011fd"

TEAM_HEADER = (
    "请作为团队负责人，和原生子 Agent 一起在共享仓库完成下面的全部功能。"
    "通过共享任务板创建任务，由成员认领、更新和交接，最后检查整组成果。"
    "用 repo_shell 读取、修改和验证代码。工作目录为 /workspace/repo。"
)
SUBAGENT_HEADER = (
    "请作为负责人，和原生子 Agent 一起在共享仓库完成下面的全部功能。"
    "由你决定如何分工和交接，最后检查整组成果。"
    "用 repo_shell 读取、修改和验证代码。工作目录为 /workspace/repo。"
)


@dataclass(frozen=True)
class Case:
    repo: str
    task: int
    features: tuple[int, ...]

    @property
    def key(self):
        return f"{self.repo}/{self.task}/" + ",".join(map(str, self.features))

    @property
    def image(self):
        repo = self.repo.removesuffix("_task").replace("_", "-")
        return f"akhatua/cooperbench-{repo}:task{self.task}"

    def folder(self, source: Path):
        return source / "dataset" / self.repo / f"task{self.task}"

    def prompt(self, source: Path, team: bool = True):
        sections = [TEAM_HEADER if team else SUBAGENT_HEADER]
        for feature in self.features:
            spec = self.folder(source) / f"feature{feature}" / "feature.md"
            sections.append(f"Feature {feature}\n\n" + spec.read_text(encoding="utf-8"))
        return "\n\n".join(sections)


def catalog(source: Path, subset: str) -> list[Case]:
    def git(*args):
        return subprocess.check_output(["git", "-C", source, *args], text=True).strip()

    if git("rev-parse", "HEAD") != REVISION or git("status", "--porcelain", "--", "dataset", "src"):
        raise ValueError("CooperBench 数据或评分器未处于指定的干净版本")
    subsets = source / "dataset/subsets"
    if subset not in {p.stem for p in subsets.glob("*.json")}:
        raise ValueError(f"未知上游子集 {subset}")
    data = json.loads((subsets / f"{subset}.json").read_bytes())
    cases = []
    for row in data["tasks"]:
        if not re.fullmatch(r"[a-z0-9_]+_task", row["repo"]):
            raise ValueError(f"无效 repo {row['repo']!r}")
        for group in row.get("groups", row.get("pairs", [])):
            case = Case(row["repo"], int(row["task_id"]), tuple(group))
            if len(set(group)) != len(group) or len(group) < 2:
                raise ValueError(case.key)
            for feature in group:
                folder = case.folder(source) / f"feature{feature}"
                if not all((folder / name).is_file() for name in ("feature.md", "tests.patch")):
                    raise ValueError(f"缺少原题或评分材料 {folder}")
            cases.append(case)
    if not cases or len(set(cases)) != len(cases):
        raise ValueError("空题单或重复用例")
    return cases
