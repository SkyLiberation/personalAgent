"""Model-facing wording for execution Todo lists."""

from personal_agent.kernel.prompt_registry import PromptSpec


_TEXT = {
    "description": "维护当前任务的执行清单。提交更新后的完整清单，省略旧项会移除，空列表会清空。保留旧项时使用所给的完整 ref 和新状态，仅为新事项写 content。最多十二项，同一时间最多一个 in_progress。进度用 pending、in_progress 或 completed 表达，发现新证据可以重新打开已完成项。简单任务可直接处理。",
    "accepted": "当前任务的 Todo 已保存。保留以下条目时使用所示的完整引用。\n{checklist}",
    "summary_progress": "已保存的 Todo 进度：{items}。运行时恢复清单及其引用。",
    "recovery": "## 当前任务的 Todo\n\n这是上次上报的完整成员、精确引用和状态。需要更新时将仍应保留的全部成员放入下一次 `todo_write`，用工具回执或这里的 ref 引用原文。\n\n{checklist}",
    "snapshot_path": "用可用的文件读取工具读取 `{path}`，可查看这一版清单的全部原文。上方列有全部成员引用与状态。",
    "stale_version": "清单基准或条目引用已失效。使用本步当前清单或最近回执里的确切引用。",
    "unknown_item": "条目引用未指向当前清单成员。请使用当前清单给出的引用，或为新事项提供新内容。",
    "duplicate_item": "同一个旧条目只能在完整清单中出现一次。",
    "active_limit": "同一时间最多允许一个进行中的事项。",
    "reading_copy_unavailable": "当前无法提供完整清单的阅读副本。请缩短新事项，保留现有事项的引用后重试。",
}


PROMPTS = {f"conversation.todo.{key}": PromptSpec(name=f"conversation.todo.{key}", version="v1",
            template=text, owner="conversation") for key, text in _TEXT.items()}
