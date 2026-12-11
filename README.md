# Agent Harness 运行时与评测

本项目研究 Agent 在有副作用的工具调用前如何使用权限、状态证据和分支预算。网购客服处理订单、物流、取消、退货、原路退款和人工工单。桌面场景处理文件读写、发布与恢复。两个场景共用风险调度器，分别用业务终态和文件终态验证。

## 在编辑器里运行

用 PyCharm 或 VS Code 打开本文件所在的 **Agent-Harness** 文件夹，选择 Python 3.10 或以上版本。

本机模型服务尚未打开时，先在编辑器运行 [customer_model.py](customer_model.py)。它支持本机 Ollama 及这台 Windows 电脑已安装模型的 WSL Ubuntu-22.04。服务启动后，在另一个运行窗口启动客服或评测。

| 你想做什么 | 打开文件并点击运行 | 运行后看哪里 |
|---|---|---|
| 网购售后交互 | [customer.py](customer.py) | 本机 Ollama 需启动并安装 `qwen2.5:7b-instruct-q4_K_M`。按运行窗口说明查询订单或确认售后操作。状态保存在 `.customer/orders.sqlite` |
| 复跑客服科研评测 | [customer_eval.py](customer_eval.py) | 点击运行后自动验证冻结文件，重放参考处置，再用本机模型运行两种策略。窗口打印通过数，逐题结果写入 `results/customer-after-sales.json` |
| 自己输入任务 | [harness.py](harness.py) | 在运行窗口输入「读取 Documents/周报素材.md，写一份周报保存到 Documents/周报.md」。模型读取账户环境变量 `DEEPSEEK_API_KEY` |
| 检验新任务 | [generalization.py](benchmarks/generalization.py) | 默认离线复查六个留出任务及两种策略，逐例报告在 [泛化实验结果](results/generalization/) |
| 复查公开数据 | [public_eval.py](benchmarks/public_eval.py) | 使用 PyYAML，先校验本地数据哈希，再执行权限和文件任务。输出在 [公开实验结果](results/public-eval.json) |

网购客服入口连接本机回环地址，使用已安装的模型权重。桌面交互使用 Windows 当前用户的模型密钥环境变量，设置或更换后需重启编辑器。

桌面交互在项目的 `.world` 里读写文件。输入 `/checkpoint` 保存检查点，`/restore 编号` 恢复检查点，`/reset` 清空对话，`/exit` 退出。如需调用真实模型复查桌面留出任务，可在编辑器的运行配置中给 generalization.py 填入参数 `--live`。

## 从研究问题找到实现和证据

网购售后的业务范围和通过门槛见[客服场景需求与验收标准](docs/网购客服场景需求与验收标准.md)。[客服实验协议](docs/客服实验协议.md)记录架构与实验隔离条件，[数据集说明](benchmarks/after_sales/README.md)记录映射和切分，[客服验证结果](docs/网购售后验证结果.md)给出首次冻结评测的成绩与失分原因。

| 研究问题 | 实现 | 如何验证 |
|---|---|---|
| 客服能否在授权范围内完成售后 | [账户与交易服务](customer_service/service.py)、[模型与业务工作流](customer_service/agent.py) | [独立裁判](benchmarks/after_sales/judge.py)、[端到端评测](customer_eval.py) |
| 谁可以对哪个文件做什么 | [门控规则](gate.py)、[授权关系](authorization.py)、[策略配置](desktop_policy.json) | [权限对照](gate_study.py)、[公开断言](benchmarks/public_eval.py) |
| 哪些状态能够隔离、恢复或发布 | [分支](branching.py)、[提交](promotion.py)、[检查点](checkpoints.py)、[外部投递](delivery.py) | [提交与恢复测试](tests/test_promotion.py)、[六个桌面任务](experiments.py) |
| 预算有限时何时分支 | [运行时](runtime.py)、[观察器](observer.py)、[调度器](agentcore/scheduler.py) | [调度仿真](benchmarks/simulation/)、[前置证据与观察器实验](benchmarks/studies/) |
| 遇到不同任务能否完成 | [模型与工具循环](loop.py)、[文件工具](tools.py) | [留出任务及评测](benchmarks/generalization.py)、[验证记录](docs/验证记录.md) |

[开题报告](docs/研究材料/开题报告.md) 提出研究问题，[目标与实现](docs/STATUS.md) 按 RC1–RC4 对照交付情况。[架构与技术选型](docs/架构与技术选型.md) 解释当前实现，[验证记录](docs/验证记录.md) 给出实际测量，[推进计划](docs/推进计划.md) 列出仍需验证的假设。答辩演示文稿、讲稿和源文件归在 [开题答辩](docs/研究材料/开题答辩/)，原始实验笔记和参考文献从 [研究材料目录](docs/研究材料/README.md) 查找。

## 复现实验

默认使用 risk_fork、写时复制、每任务 8 CU 和最多 2 次审批。启动参数 `--keep 路径` 指定应保留的对象，`--append-only 路径` 指定只能追加的文件。两者均可重复。逐次交互轨迹在 `runs/`。在编辑器运行配置中也可以填写下列脚本对应的参数。

```text
python -m pytest -q
python eval.py --mock --runtime
python benchmarks/generalization.py --suite followup --live
python -m benchmarks.simulation.policy_matrix
python experiments.py --matrix results/desktop-matrix.json --budgets 1 3 8 --fidelities 0 .25 .5 .75 1
```
