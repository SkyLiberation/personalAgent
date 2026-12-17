# ADR 0057 · Conversation 技能作用域

日期 2026-11-23。作用域已接入，两个真实样本均验证目录、正文来源及 926 页交付。工程级样本的字母顺序与默认命名未达技能规则。[验收记录](../problems/Skill-Use-Bench/SF03_t1_merge_unordered.md#工程级与用户级技能验证)

## 问题与依据

公开 PDF 用例证明技能可以被模型按名称读取。基线的实际出站工具描述由进程级 `PERSONAL_AGENT_SKILL_ROOT` 决定，同一实例只能展示一份目录。DeepSeek Harness 根据工作目录查找工程根目录，再按工程、用户和打包来源处理同名技能。[公开用例证据](../problems/Skill-Use-Bench/SF03_t1_merge_unordered.md) · [DeepSeek 目录装配](https://github.com/deepseek-ai/deepseek-harness/blob/2e39e70496aa02986ca6a820c5d497e816b69d7e/packages/skill/skill-filesystem/src/index.ts#L252-L271)

## 决定

Web 请求不含可信的本机工作路径。部署通过 `PERSONAL_AGENT_SKILL_SCOPES.projects` 将工程根绑定到 `session_id`，个人技能从运行账号的主目录发现。Web 来源绑定到实例的[固定所有者](0059-web-owner-identity.md)。各预设分别选择文件系统来源、打包来源和加载工具。[目录和加载契约](../context/skill.md)

启动时固定目录快照。已认证的 Web 会话依次选择工程、用户和部署打包来源，其他入口只使用打包来源。同名技能按优先级选定，胜出项禁用后不再回退。步骤上下文只展示可见摘要，加载时按相同身份和会话重新校验。Journal 绑定作用域目录摘要，摘要变化后须新建会话，防止继续使用已撤销的目录。

目录随步骤提供，避免把每个会话的选择写入静态工具描述。来源装配见 [ADR 0087](0087-plugin-runtime.md)。

## 验收与撤回

原验证通过 Conversation HTTP 运行 `SF03_t1_merge_unordered`。两组使用同一 PDF 和技能原件，分别配置工程与用户同名、仅用户两种来源。核对单一目录项、`project` 或 `user` 回执和最终 PDF。另查跨主体、跨会话和权限变更后的恢复拒绝。

若出现越权、来源误判或跨会话泄露，撤回相应作用域配置。
