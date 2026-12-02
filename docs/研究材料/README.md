# 研究材料

[开题报告](开题报告.md) 给出研究问题、假设和预期指标。当前实现以[架构与技术选型](../架构与技术选型.md)为准，最新实测结果见[验证记录](../验证记录.md)。

| 想了解的问题 | 实验笔记 | 对应脚本 |
|---|---|---|
| 怎样从分支的真实后果作裁决 | [P1 分支判据](P1-真重放-分支判据.md) | [fork_real.py](../../benchmarks/studies/fork_real.py) |
| 哪些冲突可以在执行前发现 | [P2 前置证据与恢复](P2-前置证据与恢复.md) | [p2_precondition.py](../../benchmarks/studies/p2_precondition.py) |
| 哪类外部效果需要独立回执 | [P3 三条防线的边界](P3-三条防线的边界.md) | [p3_branch_evidence.py](../../benchmarks/studies/p3_branch_evidence.py) |
| 观察器强度如何影响分支收益 | [P4 观察器强度与区间](P4-观察器强度与区间.md) | [p4_observer_matrix.py](../../benchmarks/studies/p4_observer_matrix.py) |
| 早期假设在哪些场景里成立 | [初步研究结果](初步研究结果.md)、[电商客服场景压测](电商客服场景压测.md) | [策略实验](../../benchmarks/studies/prelim_study.py)、[客服场景](../../benchmarks/studies/scenarios/ecom_cs.py) |

[答辩材料](开题答辩/) 收录演示文稿、随笔、逐页讲稿和可编辑 SVG。[参考文献](参考文献/) 保存本地论文材料。[项目落地路线](项目落地路线.md) 和 [架构使用流程](架构使用流程.md) 保留开题时的设计记录。
