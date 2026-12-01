# Skill 目录跨步骤复用

**状态** 独立候选，待取证

## 问题与依据

LongDS Netflix Task 2 的一份 Web 归档中，106 份声明加载工具的实发请求都带相同的 `longds-bench` 目录，整题实际只加载一次。首次加载前目录在 `messages[2]`，加载后下一步在 `messages[4]` 再披露，原正文回执已经在 `messages[3]`。目录重复发送已确认，缓存和输入成本收益待比较。[加载前](../../../.tmp/longds-task2-deepseek-flash-pair-20261128/personal/sdk/593febcdbcd44f5b8218ce2f989a1997.http.request.json) · [加载后](../../../.tmp/longds-task2-deepseek-flash-pair-20261128/personal/sdk/c3d507cf34ba45d5a3bd553f18e61340.http.request.json)

## 候选与验证条件

DeepSeek 的步骤回调检查模型可见历史中的目录摘要，在内容相同时复用已有目录。本工程目前由 Step Context 按请求物化目录。跨步骤采用上游做法须从当前获准的可见历史定位目录，且在权限变化、任务切换、历史压缩和恢复后重新判断。[DeepSeek 固定源码](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/skill/tool-skill/src/index.ts#L222-L257) · [现行 Skill 契约](../../context/skill.md)

如开展候选验证，以已封存请求定位重复和前缀变化，固定任务、模型、端点及无关配置，对照完整请求、技能发现和重载、前缀缓存与输入成本。变更后出现陈旧目录即否决候选。[请求内目录合并与选包重构](../completed/skill-loading-refactor.md)
