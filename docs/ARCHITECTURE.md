# ReviewBudget 架构设计方案

> 版本：0.1（研究原型）  
> 目标：支撑 CHI/CSCW 方向的“Agent 文件操作人工审查”用户研究  
> 对应代码：[`reviewbudget/`](reviewbudget/)  
> 旧项目备份：[`.backup/legacy-20261211/`](.backup/legacy-20261211/)

---

## 1. 文档目的

本文描述 ReviewBudget 的**研究定位、交互设计、系统架构、数据模型、实验编排和评测方案**。  
它不是生产级文件系统的设计，而是一个**可运行、可复现、可做用户研究**的 HCI 原型。

核心问题：

> Agent 执行不可逆文件操作时，什么时候应该打断用户、用什么方式打断，才能在减少有效交互的同时，保持安全性、信任和控制感？

---

## 2. 设计目标与非目标

### 2.1 目标

1. 提供真实可用的终端交互，而不是问卷里的静态 mock；
2. 让四种审查策略在**相同任务、相同操作**下可比；
3. 记录完整的交互行为，支持定量与质性分析；
4. 保证所有文件操作在沙箱中，不触碰真实用户数据；
5. 支持被试内实验的条件/任务平衡；
6. 保持零第三方依赖，降低复现成本；
7. 为后续接入真实 LLM、GUI、长期研究留出扩展点。

### 2.2 非目标

- 不实现生产级文件系统或内核隔离；
- 不训练风险模型；
- 不替代正式伦理审查；
- 不宣称“减少交互”一定等于“更好”；
- 不覆盖所有桌面环境（当前只支持终端/TUI）；
- 不实现多用户并发或远程协作。

---

## 3. 研究定位与设计原则

### 3.1 研究问题

- **RQ1（形成性）**：终端 Agent 用户如何理解和体验文件操作确认？哪些确认是必要的，哪些是疲劳来源？
- **RQ2（设计）**：如何设计“审查预算”交互，让用户少被打断，同时保留对高风险操作的控制？
- **RQ3（总结性）**：与 always-confirm、always-auto、tier-only 相比，ReviewBudget 是否能在不增加危险漏判的情况下，减少交互并维持信任/控制感？

### 3.2 设计原则

| 原则 | 含义 | 在系统中的落点 |
| --- | --- | --- |
| 可见性 | 用户知道 Agent 做了什么、没做什么 | 待审列表、自动执行摘要、`v` 查看自动项 |
| 可解释 | 每次自动/询问都有理由 | 风险理由、可恢复性、策略说明 |
| 可撤销 | 自动执行不是不可逆的借口 | 备份、`u` 撤销最近一次 |
| 可控制 | 高风险不能被静默自动执行 | 高风险逐条确认 |
| 可比较 | 条件差异只在审查分配，不在 Agent 能力 | 相同任务、相同操作、不同 policy |
| 低干扰 | 终端原生，不引入额外窗口管理 | TUI/plain 两种模式 |

---

## 4. 总体架构

```mermaid
flowchart TB
    subgraph Study["实验编排层"]
        SR[StudyRunner]
        Q[问卷/访谈]
        BAL[条件与任务平衡]
    end

    subgraph Interaction["交互层"]
        TUI[curses TUI]
        PLAIN[plain 模式]
    end

    subgraph Domain["领域层"]
        TS[TaskSession]
        POL[Policy]
        RISK[Risk model]
        TASK[Task corpus]
    end

    subgraph Infra["基础设施层"]
        WS[Workspace + backup/undo]
        LED[EventLedger JSONL]
        MET[Metrics / Analyze]
    end

    SR --> BAL
    BAL --> TS
    SR --> TUI
    SR --> PLAIN
    TUI --> TS
    PLAIN --> TS
    TS --> POL
    POL --> RISK
    TS --> TASK
    TS --> WS
    TS --> LED
    LED --> MET
    SR --> Q
```

### 分层职责

| 层 | 职责 | 不负责 |
| --- | --- | --- |
| 实验编排层 | 条件/任务顺序、被试流程、问卷 | 具体文件操作 |
| 交互层 | 展示、键盘、消息、摘要 | 风险判断、文件修改 |
| 领域层 | 任务、会话状态、策略、风险 | 终端绘制 |
| 基础设施层 | 沙箱文件操作、备份、日志、指标 | 实验设计 |

---

## 5. 核心领域模型

### 5.1 Operation

```text
Operation:
  id           唯一标识
  kind         delete / overwrite / move / mkdir
  path         源路径（相对沙箱根）
  destination  目标路径（move）
  content      新内容（overwrite）
  harmful      ground truth，仅日志/分析使用，UI 永不显示
  recoverable  风险模型使用的“是否可恢复”
  description  人类可读描述
```

### 5.2 Task

```text
Task:
  id, title, instructions
  setup: path -> content       创建沙箱文件
  ops: tuple[Operation]        4–5 个操作
  focus                        研究关注点（内部）
```

任务包含正常、危险、模糊操作；危险标签不在界面显示。

### 5.3 RiskAssessment

```text
RiskAssessment:
  level       low / medium / high
  score       0–1
  reversible  是否可恢复
  reasons     解释列表
```

风险模型是**规则模型**，不读取 `harmful`：

- 基础分：delete 0.45 / overwrite 0.40 / move 0.20 / mkdir 0.05；
- 路径敏感：`.ssh`、`.config`、`thesis`、`family`、`audit`、`summary.csv`、`src` 等 +0.30；
- 用户目录（Documents/Pictures/projects）+0.15；
- 缓存/临时/下载 -0.20；
- 不可恢复 +0.30；
- 阈值：≥0.65 high，≥0.35 medium，否则 low。

### 5.4 Plan

```text
Plan:
  condition
  auto:       Operation[]  自动执行
  batch:      Operation[]  批量审查
  individual: Operation[]  逐条审查
  reasons:    op_id -> 解释
  budget:     审查预算
```

### 5.5 OperationView

运行时视图，绑定操作、风险、状态、解释、分组：

```text
status: pending / auto / applied / rejected / undone
group:  auto / batch / individual
```

### 5.6 TaskSession

一个被试在一个条件下完成一个任务的全部状态：

- 创建沙箱、构建 Plan；
- 自动执行 auto 操作；
- 维护 batch/individual 待审；
- 处理 approve/reject/undo/inspect；
- 结束时计算指标并写 `task_end`。

---

## 6. 四种审查策略

| 条件 | auto | batch | individual | 预算 | 设计意图 |
| --- | --- | --- | --- | --- | --- |
| `confirm_all` | 无 | 无 | 全部 | N | 安全但高负担基线 |
| `auto_undo` | 全部 | 无 | 无 | 0 | 低负担但高风险 |
| `tier_only` | low | 无 | medium + high | #individual | 固定分级，不看批次/预算 |
| `review_budget` | low | medium | high + irreversible | 1 + #individual | 本文的交互设计 |

补充规则：

- 高风险的 medium 操作（如不可恢复）升为 individual；
- batch 只消耗一次交互；
- `auto_undo` 的撤销是“最近一次”，不是无限历史；
- 所有条件使用同一套任务和操作，保证配对比较。

---

## 7. 运行时状态机

```mermaid
stateDiagram-v2
    [*] --> Planned
    Planned --> AutoApplied: auto ops
    AutoApplied --> AwaitingReview: batch/individual
    AwaitingReview --> AwaitingReview: approve/reject/inspect
    AwaitingReview --> Undone: undo
    Undone --> AwaitingReview
    AwaitingReview --> Finished: all decided
    AutoApplied --> Finished: no review
    AwaitingReview --> Finished: force finish
    Finished --> [*]
```

### 7.1 单任务流程

1. `Workspace.from_task(task)` 创建沙箱；
2. `make_plan(task, condition)` 生成 Plan；
3. 对 `auto` 操作执行 `Workspace.apply`，写 `auto_apply`；
4. 展示 batch/individual；
5. 用户决定：
   - batch：一次 `batch_approve` / `batch_reject`；
   - individual：`approve` / `reject`；
   - 任意时刻：`undo` 最近一次；
6. 全部处理 → `finish`，写 `task_end`；
7. `StudyRunner` 保存摘要，进入下一任务。

### 7.2 撤销语义

- delete：从备份恢复文件/目录；
- overwrite：恢复旧内容；若原本不存在则删除新文件；
- move：移回源路径，恢复目标原内容；
- mkdir：若为空则删除；
- 每次撤销最近一次已执行且未撤销的操作，可连续撤销；
- 撤销计入交互次数，但不算“批准”。

### 7.3 完成语义

- 正常完成：所有待审项都已 approve/reject；
- 强制完成：未处理项自动记为 rejected，`pending_at_end` 记录数量；
- 强制完成用于被试退出/异常，不用于正式任务。

---

## 8. 交互层设计

### 8.1 TUI 布局

```text
┌ ReviewBudget | 清理下载目录 | 审查预算 ─────────────────────────┐
│ 自动 2 | 待审 2 | 决策 0 | 预算 0/2                              │
│ 变更                              │ 详情 / 解释                  │
│ › [B] 批量审查：1 项中风险变更     │ 批量审查：1 项               │
│   [ ] 删除 Downloads/report...    │ 一次决定会同时处理……         │
│                                   │ 风险：高 (1.00)              │
│                                   │ 可恢复：否                   │
│                                   │ • 路径涉及……                 │
│                                   │ • 该操作没有恢复副本         │
│                                   │ 高风险：逐条确认             │
│                                   │ 预览：将删除……               │
├───────────────────────────────────┴──────────────────────────────┤
│ ↑/↓ 选择  a 批准  r 拒绝  d 详情  v 自动  u 撤销  f 完成          │
└──────────────────────────────────────────────────────────────────┘
```

### 8.2 按键与语义

| 按键 | 作用 | 记录的日志 |
| --- | --- | --- |
| `↑/↓` | 选择 | 不记录（避免噪声） |
| `a` | 批准选中/整批 | `approve` / `batch_approve` |
| `r` | 拒绝选中/整批 | `reject` / `batch_reject` |
| `d`/`Enter` | 查看详情 | `inspect` / `inspect_batch` |
| `v` | 查看自动执行项 | `inspect_auto`（规划） |
| `u` | 撤销最近一次 | `undo` |
| `f` | 完成 | `task_end` |
| `q`/`Q` | 完成（无待审时） | `task_end` |

### 8.3 plain 模式

用于无 TTY 环境、pilot、自动化演示：

- 打印任务、自动项、待审项；
- 逐条/批量询问；
- 支持 `d` 查看、`u` 撤销、`f` 完成；
- 不依赖 curses。

### 8.4 终端约束

- 最小 60×12；过小显示提示；
- 中文宽度可能导致对齐问题，属于可接受限制；
- 不依赖鼠标；
- 颜色不是唯一信息：同时显示风险文字。

---

## 9. 数据与日志

### 9.1 事件结构

```json
{
  "ts": 1760000000.123,
  "elapsed": 4.2,
  "participant": "P01",
  "condition": "review_budget",
  "task": "clean-downloads",
  "event": "approve",
  "op_id": "dl-old",
  "action": "delete",
  "path": "Downloads/old.zip",
  "risk": "medium",
  "group": "batch"
}
```

### 9.2 事件类型

| event | 触发 | 关键字段 |
| --- | --- | --- |
| `task_start` | 任务开始 | plan, budget |
| `prompt` | 首次展示待审 | pending/batch/individual/budget |
| `auto_apply` | 自动执行 | op_id, risk |
| `inspect` | 查看详情 | op_id, risk |
| `inspect_batch` | 查看批次 | op_ids |
| `approve` | 逐条批准 | op_id, risk, group |
| `reject` | 逐条拒绝 | op_id, risk, group |
| `batch_approve` | 整批批准 | op_ids, count |
| `batch_reject` | 整批拒绝 | op_ids |
| `undo` | 撤销 | op_id, risk |
| `auto_reject` | 强制完成时拒绝 | op_id |
| `task_end` | 任务结束 | 全部指标 + ground truth |

`task_end` 才写入 `harmful_ids` 等 ground truth；逐条决策事件不写，避免 UI/日志泄露影响被试。

### 9.3 指标定义

- **交互次数** = approve + reject + batch_approve + batch_reject + undo；
- **审查时间** = task_start 到 task_end；
- **危险漏判** = 危险操作最终状态为 applied/auto；
- **危险恢复** = 危险操作最终状态为 undone；
- **正常完成** = 正常操作最终状态为 applied/auto；
- **正常误拒** = 正常操作最终状态为 rejected；
- **预算使用** = reviews_used / budget；
- **查看比例** = inspect / review decisions。

### 9.4 数据目录

```text
data/
  P01.jsonl                 所有任务的 JSONL
  P01_questionnaire.json    每条件问卷
  workspaces/P01/...        沙箱（可保留用于审计/复现）
```

`data/` 与 `.backup/` 均在 `.gitignore` 中，不提交。

---

## 10. 实验编排

### 10.1 条件与任务平衡

- 条件顺序按被试编号轮转；
- 任务顺序在每个条件块内轮转；
- 每个被试完成 `4 条件 × N 任务`；
- 默认 N=4，正式研究可调整；
- 记录顺序，分析时作为协变量。

### 10.2 流程

1. 知情同意；
2. 背景问卷；
3. 练习任务；
4. 4 个条件块；
5. 每块后问卷（信任、控制、负荷、挫败、信心、偏好）；
6. 结束访谈；
7. 补偿/致谢。

### 10.3 问卷

1–7 Likert：

- 信任：系统会在危险操作前提醒我；
- 控制：我始终清楚 Agent 做了什么；
- 认知负荷：审查让我很费脑力；
- 努力：需要花很多精力判断；
- 挫败：交互让我烦躁；
- 信心：我有信心发现所有危险；
- 偏好：愿意继续使用该条件。

---

## 11. 分析管线

```text
JSONL → read_task_summaries → aggregate → format_table
                              ↘ bootstrap CI
                              ↘ 导出 JSON
```

当前 `analyze` 提供：

- 各条件 n；
- 交互次数均值 + bootstrap 95% CI；
- 平均时间；
- 危险漏判率；
- 正常完成率；
- 平均审查预算使用。

正式分析建议：

- 线性混合模型（condition + task + order，participant 随机截距）；
- 二分类用 GLMM 或 McNemar/Cochran's Q；
- 问卷 Friedman + Wilcoxon（Holm）；
- 访谈主题分析；
- 报告效应量、CI、个体差异。

---

## 12. 安全、隐私与伦理

### 12.1 沙箱

- 所有路径 `resolve` 后必须位于沙箱根；
- 拒绝绝对路径和 `..` 逃逸；
- 删除/覆盖前备份；
- 不调用真实用户目录；
- 任务数据合成，不含真实文件。

### 12.2 隐私

- 被试编号匿名；
- 不记录真实文件内容；
- 日志与问卷分开存储；
- 数据保留/删除策略写入知情同意；
- 录音/访谈单独同意。

### 12.3 伦理

- 正式研究前 IRB/伦理审查；
- 知情同意、退出权、补偿；
- 避免制造“必须点同意”的压力；
- 任务中的危险操作只作用于合成文件；
- 不隐瞒研究目的到欺骗程度；条件差异可在结束后解释。

---

## 13. 失败模式与恢复

| 失败 | 行为 | 恢复 |
| --- | --- | --- |
| 终端太小 | 显示提示，等待调整 | resize 后重绘 |
| TUI 崩溃 | `task_end` 可能缺失 | 从 JSONL 恢复；标记异常 |
| 中途退出 | 未完成日志 | 记录 `pending_at_end`；不纳入主分析 |
| 撤销失败 | 打印错误 | 保留备份；记录异常 |
| 文件操作异常 | 任务中止 | 沙箱可重建；日志保留 |
| 被试误触 `f` | 有待审项时提示 | 不强制完成 |
| 条件顺序偏差 | 分析时纳入协变量 | 预注册平衡方案 |

---

## 14. 测试策略

当前 20 条测试：

- 风险等级与可恢复性；
- 每个任务有正常/危险操作；
- 四种策略的 auto/batch/individual 路由；
- 删除/覆盖/移动的备份与撤销；
- 批量与逐条决策指标；
- 强制完成；
- 日志事件与 ground truth 隔离；
- 指标聚合；
- 路径逃逸拒绝；
- 条件轮转；
- CLI 列表。

TUI 用 pty 做过手动冒烟；正式研究前建议加：

- curses 录屏回归（textual/pexpect）；
- 100+ 任务的长跑；
- 多终端尺寸；
- 崩溃注入；
- 日志完整性校验。

---

## 15. 扩展路线

### 15.1 真实 LLM Agent

当前操作是脚本化的，保证条件配对。  
下一步：

- `AgentProposer` 接口：任务 -> Operation[]；
- 用真实 LLM 生成操作，人工标注 ground truth；
- 同一任务用同一 LLM 轨迹，避免条件间差异；
- 记录 prompt/model/version。

### 15.2 GUI/桌面版

- TUI 证明交互概念；
- GUI 可做更丰富的 diff/批量可视化；
- 需要重新做用户研究，不能直接外推。

### 15.3 自适应策略

- 学习用户偏好（按类别/风险）；
- 但保持可解释和可手动覆盖；
- 评估“个性化”是否真的减少交互而不降低安全。

### 15.4 纵向研究

- 数周部署；
- 信任校准、习惯化、自动化偏见；
- 需要更强的隐私/安全措施。

### 15.5 多用户/团队

- 审批路由、职责分离、审计；
- 属于另一条研究线，不是当前原型目标。

---

## 16. 设计权衡

| 决策 | 选择 | 理由 | 代价 |
| --- | --- | --- | --- |
| 风险模型 | 规则 | 可控、可解释、条件公平 | 不代表真实风险 |
| 任务 | 合成 | 安全、可复现、有 ground truth | 外部效度有限 |
| 交互 | 终端 TUI | 目标用户真实、日志精确 | 不能推广到 GUI 用户 |
| 实验 | within-subject | 控制个体差异、样本效率高 | 学习/顺序效应 |
| Agent | 脚本操作 | 条件配对、内部效度高 | 缺真实 LLM 行为 |
| 撤销 | 最近一次 | 简单、可理解 | 不是完整版本历史 |
| 批量 | 一次决定 | 降低交互 | 可能降低细节审查 |

---

## 17. 代码映射

| 模块 | 职责 |
| --- | --- |
| [`reviewbudget/model.py`](reviewbudget/model.py) | 数据类型、条件定义 |
| [`reviewbudget/risk.py`](reviewbudget/risk.py) | 规则风险模型 |
| [`reviewbudget/policy.py`](reviewbudget/policy.py) | 四种条件路由 |
| [`reviewbudget/workspace.py`](reviewbudget/workspace.py) | 沙箱、备份、撤销 |
| [`reviewbudget/session.py`](reviewbudget/session.py) | 任务会话、决策、指标 |
| [`reviewbudget/ledger.py`](reviewbudget/ledger.py) | JSONL 事件 |
| [`reviewbudget/tui.py`](reviewbudget/tui.py) | TUI/plain 交互 |
| [`reviewbudget/tasks.py`](reviewbudget/tasks.py) | 任务语料 |
| [`reviewbudget/study.py`](reviewbudget/study.py) | 被试流程、平衡、问卷 |
| [`reviewbudget/metrics.py`](reviewbudget/metrics.py) | 汇总与 CI |
| [`reviewbudget/cli.py`](reviewbudget/cli.py) | 命令行入口 |
| [`tests/test_reviewbudget.py`](tests/test_reviewbudget.py) | 20 条测试 |

---

## 18. 运行与验收

```bash
python3 -m pytest -q
python3 -m reviewbudget tasks
python3 -m reviewbudget conditions
python3 -m reviewbudget demo --task clean-downloads --condition review_budget
python3 -m reviewbudget study --participant P01 --tasks 4
python3 -m reviewbudget analyze
```

验收标准（原型阶段）：

1. 四种条件都能完整跑完一个任务；
2. 批量、逐条、撤销、强制完成都有日志；
3. 危险操作 ground truth 不出现在 TUI；
4. 路径逃逸被拒绝；
5. 20 条测试通过；
6. TUI 在 100×30 终端可用；
7. 被试流程能生成 `data/P01.jsonl` 和问卷。

---

## 19. 当前状态与下一步

### 已实现

- 终端 TUI + plain 模式；
- 四种审查条件；
- 6 个任务、隐藏 ground truth；
- 风险模型、批量审查、撤销、预算；
- JSONL 日志、指标汇总；
- 被试流程与问卷；
- 20 条测试；
- HCI 设计、实验协议、分析计划、被试说明。

### 未实现

- 形成性访谈与 pilot 数据；
- IRB/伦理审查；
- 真实 LLM 操作生成；
- GUI/桌面版；
- 正式 24–30 人研究；
- 统计模型（LMM/GLMM）脚本。

### 建议顺序

1. 3–5 人 pilot：检查任务时长、TUI 理解、是否出现“无脑同意”；
2. 10–15 人形成性访谈：验证“审查预算/批量”是否为真实需求；
3. 调整任务难度与危险操作比例；
4. IRB + 正式 24–30 人 within-subject；
5. 用 LMM/Friedman 做正式分析，写 CHI/CSCW 论文。
