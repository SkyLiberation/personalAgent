# 网页正文提取的范围与回归证据

网页包含导航、正文和隐藏区域时，提取器选择唯一主区域，并保留忽略祖先的约束。首版在 `noscript` 祖先下也选择了正文，修正版恢复了该反事实。当前网页读取和续读契约见[上下文专题](../topics/context-engineering.md#网页来源正文保留与重读)。

三个固定页面快照与修正版的 37 项联合检查验证了正文选择。正式研究任务实际消费了修正版输出，531 条返回行的原文和列范围逐一匹配。两次整题运行分别停在回合预算和成文解析，均未交付用户答案。正文提取的局部结论仅覆盖这批快照及实际读到的内容。[修正版审计](../../.tmp/main-content-boundary-20260917/formal-target-v2/review.json) · [封存清单](../../.tmp/main-content-boundary-20260917/formal-target-v2/sealed-manifest.json)
