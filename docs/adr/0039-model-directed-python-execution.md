# ADR 0039：模型自主 Python 执行的初版决定

2026-10-21 接入。专用 `execute_python` 已由受控工作区 Bash 替换。[现行工具与沙箱](0056-bash-workspace.md)

## 背景与决定

真实 E1 搜索计数正确，报告却将 dense 52 写成 38。固定统计注入纠正主计数，仍产生排名解释矛盾。改由模型选择程序和合法输入，实际执行后消费结果，分别验证计算与报告语义。[原工具规格及结果](https://github.com/SkyLiberation/personalAgent/blob/904f3644d3b73c0997e332f1d63ec1f9e3cceba0/docs/optimization/to_verify/python-data-analysis-tool.md)

初版复用 Conversation 工具循环、原 Journal 与 Artifact。派发前冻结 Command、授权、输入、运行身份和额度；沙箱只接收许可文件和固定依赖，未知执行先对账。输出由执行系统记录，模型据此继续任务。与固定注入或任意执行平台相比，该切片只增加针对现有缺口的工具与协调。

## 历史验证与退出

接入取得局部执行、恢复与自主消费证据，统计分析整稿未通过。2026-10-22 取消用户下载与结果打包义务，历史程序、输入和双流仍按原身份归档。[交付范围决定](0037-experiment-submission-first-delivery.md)
