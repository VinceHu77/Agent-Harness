# ReviewBudget

**面向 Agentic 文件操作的终端人工审查交互研究原型。**

这个项目不是在问“怎么做一个更快的沙箱”，而是在问：

> Agent 执行不可逆文件操作时，**什么时候应该打断用户、用什么方式打断，才能减少确认疲劳，同时不降低安全感和控制感？**

目标会议方向：CHI / CSCW / UIST 等人机交互会议。  
旧版 ForkGate 运维 harness 已备份到 [`.backup/legacy-20261211/`](.backup/legacy-20261211/)。

## 现在能做什么

- 一个 Linux 终端 TUI：待审队列、风险分级、批量审查、撤销、审查预算；
- 四种可比较的审查策略：
  - `confirm_all`：每个写操作都确认；
  - `auto_undo`：全部自动执行，可撤销最近一次；
  - `tier_only`：低风险自动，中/高风险逐条确认；
  - `review_budget`：低风险自动，中风险批量，高风险逐条，并显示审查预算；
- 6 个合成文件任务，包含正常、危险、模糊操作和 ground truth；
- JSONL 交互日志、被试问卷、条件/任务平衡、指标汇总；
- 20 条 pytest 回归（不依赖第三方库）。

## 快速开始

```bash
# 列出任务与条件
python3 -m reviewbudget tasks
python3 -m reviewbudget conditions

# 交互式 TUI 演示（推荐）
python3 -m reviewbudget demo --task clean-downloads --condition review_budget

# 无 TTY 的纯文本演示
python3 -m reviewbudget demo --task clean-downloads --condition review_budget --plain

# 被试流程（先做 pilot，再正式招募）
python3 -m reviewbudget study --participant P01 --tasks 4

# 汇总 data/*.jsonl
python3 -m reviewbudget analyze

# 测试
python3 -m pytest -q
```

## TUI 操作

| 按键 | 作用 |
| --- | --- |
| `↑` / `↓` | 选择待审项 |
| `a` | 批准选中项；在批量行上批准整批 |
| `r` | 拒绝选中项；在批量行上拒绝整批 |
| `d` / `Enter` | 查看详情与 diff |
| `v` | 查看已自动执行的操作与理由 |
| `u` | 撤销最近一次自动/已批准操作 |
| `f` | 完成（有待审项时会提示） |

## 研究设计（当前版本）

- **设计**：within-subject，4 个条件 × 4 个任务；
- **被试**：24–30 名有终端/开发经验的用户（pilot 3–5 人）；
- **任务**：清理下载、释放空间、整理项目、更新配置；每个任务包含 4–5 个操作，其中有 1–2 个隐藏危险操作；
- **主要指标**：交互次数、审查时间、危险操作漏判、正常操作完成率、信任/控制感/认知负荷；
- **日志**：`data/<participant>.jsonl`，每个 prompt、approve、reject、batch、undo、task_end 都记录。

完整架构设计见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)，HCI 设计见 [docs/HCI_DESIGN.md](docs/HCI_DESIGN.md)，
实验流程见 [docs/STUDY_PROTOCOL.md](docs/STUDY_PROTOCOL.md)，
分析计划见 [docs/ANALYSIS_PLAN.md](docs/ANALYSIS_PLAN.md)，
被试说明见 [docs/PARTICIPANT_GUIDE.md](docs/PARTICIPANT_GUIDE.md)。

## 目录

```text
reviewbudget/
  model.py       Operation / Task / Risk / Plan / Condition
  risk.py        可解释规则风险模型（不读取 ground truth）
  policy.py      四种条件的审查分配策略
  workspace.py   沙箱文件操作、备份、撤销
  session.py     单任务交互状态、决策、指标
  ledger.py      JSONL 事件日志
  tui.py         curses TUI 与 plain 模式
  tasks.py       6 个研究任务与隐藏 ground truth
  study.py       被试流程、条件/任务平衡、问卷
  metrics.py     汇总与 bootstrap 区间
  cli.py         demo / study / analyze / tasks / conditions
tests/           20 条测试
docs/            HCI 设计、实验协议、分析计划、被试说明
```

## 重要边界

- 这是**研究原型**，不是已通过伦理审查或已验证的用户研究；
- 任务和文件是合成的，不是真实用户数据；
- 风险模型是规则模型，不代表真实风险校准；
- 目前只测终端/开发者用户，不能直接推广到所有桌面用户；
- 正式研究前需要 IRB/伦理审查、知情同意、被试补偿和 pilot。

## 旧项目

旧版 ForkGate（运维场景、Postgres/DB 方向、论文稿等）完整保存在
`.backup/legacy-20261211/`，不会被新项目导入或运行。
