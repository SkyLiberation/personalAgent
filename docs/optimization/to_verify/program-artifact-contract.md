# 共享程序产物读写契约 Spec

受限检索实验以确切的 Artifact 引用读取程序和配置，写入后由 Artifact 服务产生新快照。

## 1. 程序产物读写工具契约

### 模型编辑工具

模型通过 `tool_edit` 提交路径和精确替换文本。Artifact 分支从获准读取的草稿派生新快照。工作区文件由会话沙箱执行路径授权与版本检查，直接编辑的结果和权限反事实见[会话沙箱完成记录](../completed/session-sandbox-policy.md)。

### Artifact 工具与快照

| 操作 | 模型提交 | Runtime／Artifact owner 产生的结果 |
| --- | --- | --- |
| `tool_read_file` | `file_path`、`start_line`、`limit`、`start_column`，路径指向当前有权读取的确切产物 | 当前引用、`content_digest`、行号／列号、实际返回正文、`next_read` 及完整源文的 `eof_position` |
| `tool_create_artifact` | `filename`、`content_type`、`content`，正文为新生成文本 | 不可变文本快照的 `resource_ref`、媒体类型、字节数和服务端计算的 `content_digest`。文件名用于显示和导出 |
| `tool_edit` | 本节精确文本编辑声明 | 从授权快照恢复原文并派生新快照。 |

Conversation 根据调用名和当次声明校验，将 Artifact 创建和编辑分别构造成 `CreateArtifact` 和 `EditArtifact`。两者共用 `WriteArtifactArgs.request`、Journal、Gateway 和 Artifact 写入入口。程序和配置使用现有 `ResourceRef` 身份。

读取元数据及正文由同一 Artifact owner 返回为 typed 文本快照。分页和阅读坐标只是该快照的投影。新写入统一以确切 UTF-8 字节计算内容摘要，编辑检查替换文本和结果的字节上限。读、搜索、修改及执行消费同一 owner 的原文与身份。

下列为调用顺序示意，`v1`／`v2` 是返回的完整 typed 引用的人读简称，不是模型拼出的路径或版本号：

```text
tool_create_artifact(filename="fusion.py", content_type="text/x-python", content=新代码) → v1
tool_read_file(file_path="artifacts/<v1.resource_id>", start_line=15, limit=10) → 当前片段
tool_edit(file_path="artifacts/<v1.resource_id>", old_string=原实现, new_string=新实现) → v2
检索实验按 program_ref 使用指定候选版本 → 实际执行结果
```

每次创建或修改成功即提交可独立执行的快照。Artifact 路径锁定版本。两个基于同一旧引用的修改可以得到不同快照，模型明确选择要执行的引用。冻结记录继续绑定原引用，最终交付从同一引用恢复确切字节。

## 2. 消费者与状态

检索实验绑定获准程序与输入。候选冻结和最终评估分别核对实际执行及其引用。[实验执行协议](research-experiment-protocol.md) · [验收用例](research-experiment-acceptance.md)
