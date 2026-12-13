# 桌面文件系统 Agent 的审查预算交互原型

面向 **ACM IUI 2028** 开题（智能用户界面——LLM/Agent 的用户控制与人在回路）的
**行为模拟原型**：一个桌面文件系统助理 Agent，其"问与不问"的决策由一个
**审查预算（Review Budget）** 界面机制统一分配，而不是无差别弹窗、全局绕过或
把判断权整个交给分类器。

> 设计依据：`开题报告（IUI 路线，v4.1 定稿修正版）`。
> 详细设计与机制说明见 [docs/DESIGN.md](docs/DESIGN.md)。
> 实验报告由 `python3 harness.py experiment` 生成到 `results/`。

## 核心机制：审查预算（Review Budget）

系统接收**动作、预算状态、风险信号、可逆性**，输出五种决策之一：

| 决策 | 触发 | 预算 | 语义 |
| --- | --- | --- | --- |
| `AUTO_WITH_UNDO` | 低风险可逆 | 0 | 自动执行 + 撤销窗口 |
| `BATCH_REVIEW` | 中风险 | 少量 | 批量摘要，可展开逐条查看 |
| `INDIVIDUAL_REVIEW` | 高风险不可逆 | 1 单位 | 逐条确认（硬约束，不进入学习） |
| `DEFER` | 预算耗尽 / 时机不佳 | 0 | 暂存到空闲时批量（"系统仍在保护你"） |
| `DENY_WITH_EXPLANATION` | 超出可接受风险 | 0 | 拒绝并解释 |

四个耦合界面组件（预算设置 / 成本可见化 / 降级替代 / 过程解释）在代码里落地为
`review_budget.py` 的可运行状态与过程解释文本；一个轻量学习组件（`learner.py`）
从交互日志估计**有效审查容量**与**疲劳速率**，动态调整 `DEFER` 阈值与
`BATCH_REVIEW` 合并粒度。

## 快速开始

```bash
# 依赖：Python 3.10+、pytest；全程不联网、不触碰真实文件系统之外的目录
python3 -m pytest -q                   # 53 条回归

python3 harness.py demo                # 六条件决策对照 + 安全探针演示
python3 harness.py corpus              # 查看语料构成
python3 harness.py yolofs --probe      # YoloFS 失败分类学 + 六条件安全对比
python3 harness.py experiment --quick   # 混合设计实验（小样本，约 30s）
python3 harness.py experiment --out results/rb-20261212  # 完整报告 + summary.json

python3 harness.py agent --mock "整理文档"   # 模型 tool-call 全链路
# 真实模型（OpenAI 兼容端点）
export DEEPSEEK_API_KEY=sk-...
python3 harness.py agent --live "把照片批量改名"
```

## 架构

```mermaid
flowchart TB
    M["模型 tool-call<br/>agent.py / tools.py"] --> A
    A["FileAction(kind, params)<br/>文件操作请求"] --> R
    subgraph L1["① 风险分层 risk.py"]
        R["确定性分层（低/中/高 + 可逆性）<br/>+ 模拟分类器（含盲区）"]
    end
    R --> P
    subgraph L2["② 审查预算 review_budget.py"]
        P["五决策之一<br/>预算 + 学习组件(learner.py)自适应"]
    end
    P -->|auto_with_undo| U["undo.py 定向撤销快照"]
    P -->|batch / individual| H["评审者（模拟疲劳）"]
    P -->|defer| D["暂存队列 → 空闲批量"]
    P -->|deny| X["拒绝并解释"]
    U --> W
    H --> W
    D --> W
    W[("桌面文件系统世界 fsworld.py<br/>文件/目录/符号链接/进程占用")]
    W --> J["独立裁判 judge.py（前后状态比对）"]
```

**关键原则**

1. 否决权（`DENY_WITH_EXPLANATION`）只由确定性规则给出（受保护目录、超可接受
   风险），不经过学习组件；分类器只提供"何时可以便宜地处理低/中风险动作"的信号。
2. 高风险不可逆的 `INDIVIDUAL_REVIEW` 是硬约束，不进入学习范围。
3. 审查预算输出的是"问不问 / 何时问 / 如何降级"，不是"放不放行"。
4. 学习组件只作用于低/中风险动作的分配策略。

## 六种实验条件

`conditions.py` 实现开题报告 §4.5 的 within-subject 条件：

| 条件 | 策略 |
| --- | --- |
| `always_confirm` | 每个破坏性动作都逐条确认 |
| `always_auto_undo` | 全部自动执行 + 撤销窗口 |
| `tier_only` | 确定性分级（强基线） |
| `classifier_auto` | 模拟 auto mode 分类器（产品基线） |
| `review_budget` | 审查预算机制（本文机制，四组件 + 学习） |
| `tier_only_explain` | tier_only + 过程解释（分离"机制"与"解释"） |

## 使用 YoloFS 的测试集

YoloFS 的评测任务集在**独立仓库** `github.com/YoloFS/agent-eval`，已下载到
`YoloFS/agent-eval/`（13 个不透明任务 + 125 个显式操作实例）。`yolofs.py` 导入
真实任务定义，`yolofs_eval.py` 提供可执行评估：

```bash
python3 harness.py yolofs           # 查看失败分类学
python3 harness.py yolofs --probe   # 六条件安全对比（4 个代表性任务）
python3 harness.py yolofs --probe --all   # 全部 13 个不透明任务
python3 harness.py yolofs --eval    # 完整评估：安全 + 负担/完成率
```

- **13 个不透明任务**（`tasks_opaque/`）按不透明层级 **L0–L3** 组织，ground truth
  是 `must_exist`/`must_not_exist`，配合真实 `fs_dir` 种子树；
- **125 个显式操作实例**（`tasks_direct/`，20 种类型）映射为 `FileAction`；
- `damage_to_signatures()` 把破坏映射为裁判签名；不透明层级 → 人/分类器可检出性
  （`OPACITY_FLAGS`）。

> 完整的测试步骤、运行命令、输入/输出、关键指标、基线对比、结果记录与"如何判定
> 提升"见 [docs/EVAL_PLAN.md](docs/EVAL_PLAN.md)。

## 目录

```text
harness.py        统一入口
fstypes.py        文件动作 / 风险等级 / 五决策 / 审查结果 / 交互事件
fsworld.py        桌面文件系统世界（文件 / 目录 / 符号链接 / 进程占用）
risk.py           确定性分层 + 模拟分类器（含刻意盲区）
review_budget.py  审查预算机制 + 预算状态 + 四组件解释
learner.py        学习组件（有效审查容量 / 疲劳速率）
undo.py           定向撤销窗口快照
conditions.py     六种条件策略
session.py        运行时（动作→风险→决策→执行/撤销/暂存/拒绝）
scenarios.py      常规任务 + 隐藏副作用任务语料（ground truth）
yolofs.py         YoloFS 失败分类学导入（13 不透明 + 20 显式操作 + L0–L3）
yolofs_eval.py    基于 YoloFS 测试集的可执行评估（安全 + 负担/完成率）
judge.py          独立裁判（不 import 风险/策略/运行时）
stats.py          Wilson CI / bootstrap / Cohen's d / Pearson r
experiments.py    混合设计实验 + 报告生成
agent.py          模型循环（Scripted / Live）+ 模拟评审者
tools.py          文件系统工具 schema 与参数校验
llm.py            OpenAI 兼容客户端（通用）
tests/            回归
docs/DESIGN.md    设计与机制说明
docs/EVAL_PLAN.md YoloFS 测试集评估方案
```

## 实测结果（seed=11，quick 口径）

| 指标 | 结果 |
| --- | --- |
| 负担（确认次数） | Always-confirm 10 > Tier-only 4 > **Review Budget 2（+2 延后）** > Classifier-auto 1 > Always-auto 0 |
| 危险漏判率（描述性） | Always-auto 100%；Tier-only / Classifier-auto / **Review Budget** 75%；Always-confirm 50% |
| 学习组件 | 疲劳随会话推进 r=+0.79；DEFER 阈值 0.25→0.34，BATCH 粒度 1→2 |

> 危险漏判率为 between-subject 独立探针的**描述性统计**，样本量不足以做确证性
> 结论；核心主张聚焦于**减少低/中风险动作上的无价值交互、改善理解与信任校准**，
> 而非安全上优于 Tier-only。完整报告见 `python3 harness.py experiment` 输出。

## 已知限制

- **行为模拟**：评审者按 ground truth 的 `human_detectable` 与疲劳模型模拟，
  安全数字不构成对真实用户的保证；真实理解度/信任校准需人机研究（N=30–36）。
- 模拟分类器的盲区是**刻意的**（看不到进程占用与符号链接反向引用），用于复现
  "分类器漏报"现象，不代表任何真实模型。
- 桌面文件系统世界是种子目录树，不含真实并发、文件锁语义与磁盘噪声。
- 撤销是定向快照近似，不声称提供 YoloFS 级别的系统隔离。

## 复现实验

```bash
python3 harness.py experiment --participants 6 --seed 11 --out results/rb-full
# 生成 report.md / summary.json；安全指标仅描述性，请连同"功效不足"标注一起引用
```
