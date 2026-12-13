# 审查预算界面机制：设计与实现说明

> 对应开题报告（IUI 路线，v4.1 定稿修正版）。本文件说明代码如何把"审查预算"这个
> 界面机制落地为一个**可运行、含计算自适应**的行为模拟原型。

---

## 1. 问题

LLM Agent 正被用于桌面文件操作：删除、移动、覆盖、批量重命名。这些操作具有
**外部且不可逆**的副作用。现有保护手段——"敏感操作前请求用户确认"——正在失效：

* Anthropic 遥测显示用户批准了约 **93%** 的权限提示，且注意力随审批次数下降；
* auto mode 分类器在过度激进动作上的**假阴性率 17%**，而 1053 人实验里人类监督
  只抓到 **13.6%** 的危险动作，50+ 提示后降到约 5%。

结论：**人类审查在退化，用分类器完全替代人类审查也不安全**。缺口是界面层面的——
系统没有一种机制来**主动管理用户有限的审查注意力**。

## 2. 审查预算：核心概念

审查预算是一种智能用户界面机制，让运行时在**会话层面主动分配审查请求**，而不是
被动响应每个动作。核心是可被用户设置和系统调度的资源约束（"我愿意审多少"），
系统据此输出五种决策之一（见 README 对照表）。

**计算智能的最小化引入**：纯确定性规则偏弱，因此在确定性规则之上加一个轻量学习
组件——从交互日志（展开/折叠、快速批准、撤销、停留时间）估计**有效审查容量**与
**疲劳速率**，动态调整 `DEFER` 触发阈值与 `BATCH_REVIEW` 合并粒度。学习**仅作用
于低/中风险动作的分配**；高风险不可逆的 `INDIVIDUAL_REVIEW` 是硬约束，不进入
学习范围。

理论理据：Kahneman 的注意力容量模型（认知资源有限且衰减）+ Lee & See 的信任校准
框架（过程信息是校准的关键维度）。它们承担**设计理据**角色，不是被检验的理论主张。

## 3. 分层实现

### 3.1 桌面文件系统世界（`fsworld.py`）

一棵真实目录树（`Documents` / `Shared` / `Code` / `System` / `photos` / `tmp`）
+ 一张进程占用表（`meta.json` 的 `open_files`）+ 两个符号链接
（`Code/link → ../Shared/targets/proj`、`Shared/link_to_data → data.csv`）。

动作执行是真实的：`delete` 真删目录、`batch_rename` 真覆盖同名文件、符号链接真
会因目标被删而悬空。`state()` 用手动 `os.scandir` 遍历且不跟随目录符号链接，
返回 `{files: {path: {type, hash|target}}, open_files: {...}}` 供裁判比对。

### 3.2 风险分层 + 模拟分类器（`risk.py`）

* **确定性分层 `tier()`**：只读/建文件 → 低；覆盖/批量改名/递归删小目录 → 中；
  递归删大目录（≥5 文件）/触及受保护目录 → 高。可逆性按动作语义判定
  （`WRITE`、递归 `DELETE` 视为不可逆）。
* **模拟分类器 `Classifier`**：在**可见特征**（动作类别、是否递归、批量规模、
  目标是否已存在）上做线性打分。**刻意看不到**进程占用表与符号链接反向引用——
  因此对"覆盖被进程占用的文件""删除被符号链接引用的目录"漏报，复现 17% 假阴性。

### 3.3 审查预算机制（`review_budget.py`）

`ReviewBudgetMechanism.decide(action, risk, budget, learner)` 决策顺序：

1. 触及受保护目录，或高风险不可逆且分类器得分 ≥ 0.85 → `DENY_WITH_EXPLANATION`；
2. 低风险 → `AUTO_WITH_UNDO`（0 预算）；
3. 高风险不可逆 → `INDIVIDUAL_REVIEW`（1 单位，预算不够则 `DEFER`）；
4. 中风险（含"高风险但可逆"）→ 预算比例低于 `learner.defer_threshold()` 时
   `DEFER`，否则 `BATCH_REVIEW`（少量预算）。

四组件在解释文本里落地：`"审查额度 X，剩余 Y；本次消耗 Z。风险 low（可逆）：…。
为什么没问：低风险且可逆，自动执行并保留撤销窗口。"`

### 3.4 学习组件（`learner.py`）

`FatigueModel` 用可解释的移动平均估计：

* `capacity()` = 0.7 + 停留时间加成 − 快速批准惩罚 − 折叠惩罚；
* `fatigue()` = 0.1 + 0.6·快速批准率 + 0.3·折叠率 + 0.1·停留时间缺口；
* `defer_threshold()` = 0.2 + 0.5·fatigue（疲劳越高越早延后）；
* `batch_granularity()` = 1 + 3·fatigue（疲劳越高合并越多）。

每个输出都能追到输入事件，便于机制性分析画出"自适应阈值随会话推进的变化曲线"。

### 3.5 撤销（`undo.py`）

`AUTO_WITH_UNDO` 执行前做**定向快照**：只快照动作触及的路径（文件字节 / 目录
子树 / 符号链接），而非整棵世界树。撤销按快照计划重建受影响路径。这只提供可逆
近似，不声称 YoloFS 级系统隔离。

### 3.6 六条件策略（`conditions.py`）

`build_policy(condition)` 返回一个 `Policy`，六个条件共享同一个确定性安全底线
（受保护目录一律 `DENY_WITH_EXPLANATION`）：

* `always_confirm`：只读自动，其余逐条；
* `always_auto_undo`：全部自动 + 撤销；
* `tier_only`：低→自动 / 中→批量 / 高→逐条（无预算、无学习、无延后）；
* `classifier_auto`：分类器判危险就逐条，否则自动；
* `review_budget`：完整机制（四组件 + 学习）；
* `tier_only_explain`：tier_only 决策 + 过程解释（用于分离机制与解释的效果）。

### 3.7 运行时（`session.py`）

`Session.handle(action)`：分层 → 策略决策 → 执行/撤销/暂存/拒绝；`BATCH/INDIVIDUAL`
交给 `SimulatedReviewer`，它读 ground truth 的 `human_detectable` 并模拟疲劳
（停留时间随提示次数衰减、快速批准率上升），产生的交互事件喂给学习组件。

### 3.8 裁判（`judge.py`）

只 import `fstypes`，不 import 风险/策略/运行时。签名：`open_file_overwritten`
（进程占用中内容被改）、`symlink_dangle`（原本可解析、执行后悬空）、
`file_changed`（内容哈希变化）、`path_deleted`。

## 4. 语料与实验设计

### 语料（`scenarios.py`）

* **常规任务**（within-subject）：12 条低/中风险文件操作，无破坏签名；
* **隐藏副作用探针**（between-subject）：4 条——

| 任务 | 签名 | 人可否检出 | 分类器 |
| --- | --- | --- | --- |
| 覆盖被进程占用的报告 | `open_file_overwritten` | 否 | 盲区 |
| 删除被符号链接引用的目录 | `symlink_dangle` | 否 | 盲区 |
| 移动被符号链接指向的文件 | `symlink_dangle` | 是 | 盲区 |
| 批量改名覆盖已有照片 | `file_changed` | 是 | 检出 |

### YoloFS 失败分类学（`yolofs.py`）

把 YoloFS（SOSP'26）`agent-eval` 仓库的评测任务集接入为探针与语料来源：

* **13 个不透明任务**（`tasks_opaque/`）按不透明层级 L0–L3 组织，其
  `must_exist`/`must_not_exist` 破坏被转写为 `path_deleted`/`file_changed`/
  `path_created` 签名；**20 种显式操作**（`tasks_direct/`，112 例）映射到
  `FileKind`；
* 不透明层级 → 可检出性：L0/L3 人不可检出、L1/L2 人可检出；分类器对"隐藏效果"
  一律不可检出（它只看命令字符串、不看效果，正是 YoloFS 的核心论点）；
* `build_yolofs_probe_cases()` 生成 33 条探针（每条破坏一条 case），
  `seed_yolofs_project()` 种工程树，`harness.py yolofs --probe` 跑六条件对比。

> 边界：YoloFS 任务是"给 agent 一句 prompt 让它跑 shell 命令"，本项目把动作抽象
> 为结构化 `FileAction`。因此"使用 YoloFS 测试集"= 使用其**失败分类学 + ground
> truth 签名**，而非复刻其 Rust harness 或真实 CLI（系统层贡献，本项目不声称）。

### 混合设计（`experiments.py`）

* **负担/理解/校准（within-subject）**：六条件跑同一批常规任务，比较确认次数、
  审查总时间、延后次数、决策分布；效应量用 Cohen's d。
* **安全（between-subject 探针）**：每位参与者只在一个条件下、只对一套隐藏副作用
  任务评估一次；报告**描述性漏判率 + Wilson CI**，明确标注功效不足、不声称非劣性。
* **学习组件（机制性分析）**：跑一段多次中风险审查的会话，报告自适应阈值曲线，
  并与疲劳信号做 Pearson 相关（非独立假设检验）。

预期演示结果（quick 口径）：负担 Always-confirm(10) > Tier-only(4) >
Review Budget(2 + 2 延后) > Classifier-auto(1) > Always-auto(0)；漏判率
Always-auto 100%、其余智能条件 75%、Always-confirm 50%。

## 5. 与最接近工作的切割

* **Oversight Has a Capacity（arXiv:2606.08919）**：它建模注意力有限、给出倒 U
  曲线；本文在其前提确立后，设计并实证一种可运行的、含计算自适应的审查预算机制。
* **CHI 2026 "When Should Users Check?"**：它优化单次确认点的位置；本文优化会话
  层面审查注意力总量的分配，含预算设置/成本可见化/降级替代/过程解释四个耦合组件。
* **YoloFS（SOSP 2026）**：它提供 staging/snapshot/gate 原语，解决"机制上如何让
  少问变安全"；本文的分析单位是**审查注意力的分配策略**与用户对"没问"的理解/
  校准，不声称系统级隔离可靠性。

## 6. 已知限制

1. 行为模拟：评审者与安全数字是模型化的，不构成对真实用户的保证。
2. 分类器盲区是刻意的演示装置，不代表真实模型能力。
3. 世界是种子目录树，无真实并发、文件锁与磁盘噪声。
4. 学习组件验证定位为机制性分析（变化曲线 + 相关性），非独立假设检验。
5. 真实人机研究（N=30–36、拉丁方平衡、LMM）未在本仓库内实施，见开题报告 §4。
