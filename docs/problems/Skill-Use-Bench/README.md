# Skill-Use-Bench 评测结果

## 整体表现

| 指标 | personalAgent 插件配置 |
| --- | --- |
| 用例 | `SF03_t1_merge_unordered` |
| 抽查覆盖 | 1/1 |
| 结果 | 926 页，检查 11/11 |
| 生成侧模型调用 | 7 |
| 已记录 token | 49,575 |
| 采集命令耗时 | 207.26 秒 |
| 运行标识 | `skill-volume`、`skill-rescore` |

使用内置 pdftk-server。五份原件未变，页序、文字和页面尺寸均通过检查。相同封存轨迹按成功回执和实发正文复评，技能触发与遵循均为 1.0。

[配置与统计口径](../../evals/README.md#插件接入验证)。本地记录在 `.tmp/eval-plugins-1213/skill-rescore/personal-agent/rubric-score.json`。
