"""模型产物写入的版本化工具说明。"""

from personal_agent.kernel.prompt_registry import PromptSpec


PROMPTS = {
    "artifact.write.description": PromptSpec(
        name="artifact.write.description",
        version="v6-canonical-write",
        owner="artifacts",
        output_contract="WriteArtifactArgs -> ArtifactWriteReceipt",
        template="保存本任务的 Python 程序、JSON 配置或 Markdown 草稿。创建或编辑后返回新快照。",
    ),
    "artifact.create_action.description": PromptSpec(
        name="artifact.create_action.description",
        version="v2-literal-edit",
        owner="artifacts",
        output_contract="CreateArtifact -> ArtifactWriteReceipt",
        template=(
            "新建 Python、JSON 或 Markdown 草稿。直接提交文件名、媒体类型和完整正文。"
            "成功后返回新草稿引用。编辑已有草稿时使用 tool_edit。"
        ),
    ),
    "artifact.edit_action.description": PromptSpec(
        name="artifact.edit_action.description",
        version="v4-workspace-file-edit",
        owner="artifacts",
        output_contract="LiteralTextEdit -> ArtifactWriteReceipt | WorkspaceEditResult",
        template=(
            "精确编辑已有 UTF-8 文件。file_path 使用实际路径，当前可用前缀为 {paths}。"
            "从读取结果或当前会话刚完成的写入获取原文。匹配保留空格和缩进，统一 CRLF 和 LF。"
            "默认要求恰好一次匹配。replace_all 为 true 时替换全部匹配。"
            "Artifact 返回新快照路径。工作区文件原地更新，并返回替换次数和新版本。"
        ),
    ),
    "artifact.edit_action.workspace_guard": PromptSpec(
        name="artifact.edit_action.workspace_guard", version="v2", owner="artifacts",
        template=(
            "编辑工作区文件前先用 tool_read_file 读取该路径。成功编辑会记录新版本，可继续编辑。"
            "文件经其他操作改写后，重新读取当前版本再编辑。"
        ),
    ),
    "artifact.edit_action.workspace_read": PromptSpec(
        name="artifact.edit_action.workspace_read", version="v2", owner="artifacts",
        template="读取获准路径下的工作区文件会记录文件版本。若返回 next_read，可用它续读。",
    ),
    **{
        f"workspace.file.{name}": PromptSpec(
            name=f"workspace.file.{name}", version="v1", owner="workspace", template=message,
        )
        for name, message in {
            "invalid_path": "请使用工具声明中的完整工作区文件路径。",
            "permission": "当前会话权限或目录绑定不允许此文件操作。",
            "regular_file": "请指定工作区中的普通文本文件。",
            "unobserved": "FS_NOT_OBSERVED：先用 tool_read_file 读取文件，再提交编辑。",
            "stale": "FS_STALE_VERSION：文件已经改变或消失，请用 tool_read_file 重新读取后再编辑。",
            "platform": "当前执行环境无法校验工作区目录身份。",
            "directory": "工作区目录当前不可用。",
            "unreadable": "工作区文件不可读。",
            "busy": "工作区被占用，请稍后重试。",
            "deadline": "当前轮次已到截止时间，不能开始新的工作区编辑。",
            "utf8": "请选择 UTF-8 文本文件。",
            "unknown": "工作区编辑的结果无法确认。请读取当前文件并核对。",
        }.items()
    },
    **{
        f"artifact.edit_action.field.{name}": PromptSpec(
            name=f"artifact.edit_action.field.{name}", version="v1", owner="artifacts", template=description,
        )
        for name, description in {
            "file_path": "读取回执或 Artifact 写入回执所对应的实际文件路径。",
            "old_string": "要替换的非空原文，保留空格和缩进。",
            "new_string": "字面替换文本。空字符串删除匹配。",
            "replace_all": "替换所有匹配。默认 false，要求 old_string 恰好匹配一次。",
        }.items()
    },
}
