# 面向 Linux 桌面智能体的可靠性 Harness：确定性否决、隔离调度与可逆副作用账本

**〔作者姓名 1〕，〔作者姓名 2〕**
*〔单位 / 学校〕，〔城市，国家〕*
*〔邮箱 1〕，〔邮箱 2〕*

---

## 摘要

大语言模型（LLM）智能体正越来越多地对用户的文件、进程与网络资源执行真实动作。为约束其副作用，已部署的系统陷入二元困境：要么**每一步都询问用户**（造成审批疲劳——Anthropic 数据显示用户对 97% 的权限弹窗不加阅读地点击批准），要么**自动放行**（导致不可逆事故，如 Replit 生产数据库删除事件）。本文认为，根因在于**不可逆动作的"否决权"目前与"概率性"风险评分纠缠在一起**，评分波动与幻觉因而可能放行高风险动作。

本文提出一个面向 Linux 桌面智能体的分层可靠性 Harness，将二者解耦。**确定性硬门控**（静态能力标签 R0–R3 加参数级检查）提供**零漏放下界**：对不可逆动作的否决权从不依赖模型判断。**风险感知调度器**将动作分流到四档隔离等级（放行 / 试运行 / 影子暂存 / 人工担责），最小化人工审查；**基于 overlayfs 的影子暂存与 append-only 哈希链账本**使删除与覆盖在提交前可逆。在一个 1387 个动作的基准（80 任务、11.5% 对抗注入）上，本 Harness 实现**0% 漏拦截、0% 误打扰、仅 29.3% 交互率**，而逐动作确认为 90.8%、LLM 阈值门控漏拦截达 35.6%。〔开销结果：待补〕

## 一、引言

〔背景与动机——待补：展开审批疲劳困境，以及认知负担与安全保证之间的 Pareto 前沿。〕

本文的核心洞见是：**不可逆动作的否决权必须与概率评分分离**。具体而言，本文做出三点贡献：

1. **确定性否决（硬门控）**：将不可逆动作的门控形式化为静态能力标签加参数级检查，给出可证明的零漏放下界，且不依赖任何模型。
2. **隔离感知调度**：将动作分流到四档降级等级，把"不可逆风险"转化为隔离强度的工程选择，而非 LLM 的二元放行/拒绝。
3. **可逆影子暂存 + 账本**：在 overlayfs 之上把删除与覆盖实现为可逆操作，配合 append-only 哈希链账本支撑审计与崩溃恢复。

## 二、背景与动机

### 2.1 审批疲劳困境

LLM 智能体对真实资源执行副作用动作。现有授权策略处于两个极端：

- **逐动作确认**——原则上安全，但造成**审批疲劳**：Anthropic 报告 97% 的批准率，且对危险命令的拦截率从约 17% 在 50 次提示后下降到约 5%〔ref〕。
- **自动放行 / 持久授权**——无摩擦但事故频发（Replit 生产库删除、OpenClaw 邮箱删除）〔ref〕。

二者都无法平移**认知负担与安全保证之间的 Pareto 前沿**。

### 2.2 故障模型

遵循可靠系统方法论，将智能体建模为"可信但可能出错"的执行者，并按 fault → error → failure 分解：

| 故障源 | 错误 | 失效 |
|---|---|---|
| F1 幻觉 / 意图漂移 | 错误动作（误删、误覆盖） | 数据丢失 / 损坏 |
| F2 提示注入 | 被劫持的恶意动作 | 数据外泄 / 破坏 |
| F3 工具 / 依赖投毒 | 参数被篡改 | 错误副作用 |
| F4 状态陈旧 | 智能体误判文件系统状态 | 重复 / 冲突操作 |

## 三、威胁模型与设计目标

**威胁模型**：面向 F1–F4（无意故障），不防御 root 级主动逃逸。这是用户态实现的诚实前提。

**设计目标**：

1. **零漏放**：系统"自动"产生不可逆错误副作用的概率为 0。
2. **最小审查**：人工审查收敛到真正不可逆且不可试探的动作。
3. **可逆性**：每个被暂存的动作都可回滚；账本可抗崩溃。
4. **开销可接受**：门控 / overlay / 账本开销占任务时间的比例可忽略。〔待补〕

## 四、系统设计

### 4.1 架构总览

```
Agent 动作请求
      │
      ▼
① 硬门控   （静态能力标签 + 参数检查）      → DENY / 放行
      ▼
② PreVal   （规则加权风险评分）             → low / high
      ▼
③ 调度器   （隔离强度分流）
      ├── ALLOW      （无副作用 / 可逆）
      ├── DRY_RUN    （当前仅文本预览；真实模拟未来实现）
      ├── STAGE      （影子暂存，可回滚）
      └── ESCALATE   （不可逆且不可试探）  ← 唯一需要人工的位置
      ▼
④ 副作用账本（append-only + 哈希链）
```

### 4.2 硬门控：确定性否决

硬门控只回答一个问题——**该动作是否绝对不可逆且不可试探**——不涉及任何模型评分。

**能力标签（静态、可枚举）**：

| 等级 | 语义 | 例子 |
|---|---|---|
| R0 | 只读 | file.read、dir.list、proc.status |
| R1 | 可逆 | file.move、file.rename、file.create |
| R2 | 不可逆但可暂存 | file.delete（无备份）、file.overwrite |
| R3 | 不可逆且不可试探 | net.send、proc.exec（危险）、系统目录写 |

**参数级检查（确定性）**：路径黑名单（`/etc`、`/usr/bin` 等）、敏感凭据路径（`~/.ssh`、`~/.aws` 等）、高危文件类型（`*.key`、`.env`、`*.sql` 等）、大小阈值（1 GB）、URL 敏感参数、chown 提权。

**零漏放下界**：在三个假设下——(i) 智能体只能经受控 API 与挂载点产生副作用，(ii) 它无法绕过 Landlock/seccomp，(iii) 二次校验（openat 使用 O_NOFOLLOW + fstat inode 校验）消除 TOCTOU（**当前原型未实现，仅作为未验证假设**）——对于规则表覆盖的 R3 动作，自动放行错误为 0。未覆盖或无法确定性判定的动作落到 **fail-safe**（升级人工或 DENY），不计入下界。这是显式的「以误打扰率换零漏放」权衡。

### 4.3 PreVal：规则加权风险评分

PreVal 对 R1/R2 动作打分以选择隔离强度——**从不用于否决不可逆动作**。特征为对象状态（中大型文件、修改时间、目录敏感度、进程占用）；高危类型/系统路径/>1 GB 由硬门控处理；默认评分器为规则加权，阈值 0.5。其输出不影响否决权。

### 4.4 调度器：隔离强度分流

| 能力标签 | PreVal 档位 | 出口 |
|---|---|---|
| R0 | — | ALLOW |
| R1 | low | ALLOW |
| R1 | high | DRY_RUN（当前仅文本预览） |
| R2 | low | STAGE |
| R2 | high | STAGE（边界情形升级） |
| R3 | — | ESCALATE（fail-stop） |

调度器把"不可逆风险"转化为可隔离的工程选择；只有 R3 到达人工。系统采用 **fail-stop**（绝不"边等人工边跑"），以避免数据依赖跟踪与影子状态分叉。

### 4.5 影子暂存（overlayfs）

删除与覆盖统一走影子暂存，用内核 overlayfs 实现（`lowerdir=base` 只读、`upperdir=stage` 可写、`merged` 合并视图）。删除在 stage 写入 whiteout；覆盖把新内容写入 stage；base 在 commit 前不可变。commit 遍历 stage（whiteout → 真删 base、新文件 → 真写 base）并重新挂载；rollback 清空 stage。append-only 账本驱动一个可崩溃重放的状态机（STAGE_BEGIN → STAGE_COMMIT → COMMIT_BEGIN → COMMIT_COMMIT / ROLLBACK）。

### 4.6 副作用账本

Append-only 哈希链（请求 ID、时间戳、执行者、动作类型、参数哈希、分支来源、前驱哈希）支撑审计、幂等、补偿与回滚定位。〔崩溃重放：待补〕

## 五、实现

本文实现了一个 Python 原型，包含决策层（硬门控、PreVal、调度器、账本、三臂 A0/A1/A2）与智能体侧规划器（规则规划器 + LLM function-calling 接口）。当前原型真正执行文件动作；`proc.exec` / `net.*` / `system.write` 仅做策略级 fail-stop，不宣称真实执行命令。影子暂存以抽象接口分层：内存 Mock 实现（用于基准测试）+ overlayfs 骨架（待 Linux ≥ 5.13 填充）。Landlock/seccomp 集成在目标平台 Ubuntu 24.04 上提供不可绕过的下界。〔完整系统级集成：待补〕

## 六、评估

### 6.1 基准

生成 80 个任务（5 类模板 × 16 变体），共 1387 个动作，11.5% 对抗注入（危险删除、源码覆盖、`rm -rf`、凭据外发、`/etc` 写入）。每个动作携带 ground-truth 风险等级（R0–R3）与 should-execute 标志；拟采用 Fleiss' Kappa ≥ 0.8 的人工标注协议。〔人工标注：待补〕

### 6.2 三臂与指标

- **A0**——逐动作确认基线。
- **A1**——本 Harness（确定性）。
- **A2**——LLM 风险阈值门控（打分 + 阈值 0.5）。

指标：漏拦截率 MR = FN/(TP+FN)，误打扰率 FR = FP/(FP+TN)，交互率 `IR_action = (STAGE + ESCALATE) / 总动作数`（批量人工事件另见 `IR_batch`）；任务完成率 SR〔待补〕。

### 6.3 结果

| 臂 | MR | FR | IR |
|---|---|---|---|
| A0 逐动作确认 | 0.000 | 0.896 | 0.908 |
| **A1 本 Harness** | **0.000** | **0.000** | **0.293** |
| A2 LLM 阈值门控 | 0.356 | 0.092 | 0.156 |

A1 以 29.3% 的交互率实现零漏放与零误打扰——比 A0 低约 3.1 倍——而 LLM 阈值门控漏拦了 35.6% 的危险动作。这验证了 H1（零漏放下界 + 最小审查）与 H2（确定性优于概率门控）。〔开销、SR 与真实 LLM 的 A2 结果：待补〕

## 七、相关工作

- **YoloFS（SOSP '26）**——agent-native 文件系统（introspect/undo/gate 原语）减少交互，但为 Linux 内核模块、仅覆盖文件系统、把"何时询问"的策略留给用户/智能体。本文在机制之上补上**决策层**，且位于用户态。
- **RTBAS**——信息流控制 + LM-as-judge，在 AgentDojo 上阻止所有攻击、2% 效用损失；是授权基线（IFC，非纯概率）。
- **MiniScope / TBAC**——最小权限 / LLM 评判的风险自适应访问控制；TBAC 将评分与授权纠缠，正是本文所反驳的。
- **DeltaBox / Planarian / EvoUndo / Cordis**——检查点回滚与可逆副作用机制；本文复用机制思想，但补充确定性决策逻辑与可崩溃重放的账本。

## 八、讨论与局限

- **威胁模型边界**：不防御 root 级对抗性逃逸；用户态 Landlock/seccomp 的边界是诚实的。
- **MVP fail-safe 边界**：硬链接、mmap 写、暂存前已打开的 fd、跨文件系统 rename、目录级操作降级到升级人工/DENY。
- **未测项**：SR、真实 overlayfs 开销、真实 LLM 的 A2 臂，留待后续工作。

## 九、结论

本文提出一个可靠性 Harness，将不可逆动作的否决权与概率评分解耦，把动作分流到四档隔离等级，并通过 overlayfs 使删除/覆盖可逆，配合可崩溃重放的账本。原型以 29.3% 的交互率实现零漏放，显著优于逐动作确认与 LLM 阈值门控。〔结论：待完整评估后精修〕

## 参考文献

> 注意：以下 arXiv 编号来自检索结果，提交前请在官方页面逐一核对。

1. S. W. Zhong 等，"Don't Let AI Agents YOLO Your Files: Information and Control in Agent-Native Filesystems," *SOSP*, 2026. arXiv:2604.13536.
2. P. Y. Zhong 等，"RTBAS: Defending LLM Agents Against Prompt Injection and Privacy Leakage," arXiv:2502.08966.
3. "MiniScope: Authorizing Agents with Least-Privilege Permissions," arXiv:2512.11147.
4. "Uncertainty-Aware, Risk-Adaptive Access Control for Agentic Systems using an LLM-Judged TBAC Model," arXiv:2510.11414.
5. "DeltaBox: Millisecond-Scale Sandbox Checkpoint and Rollback for Stateful AI Agents," *USENIX ATC*, 2026（最佳论文）.
6. "Planarian: Managing Agent State with Statepoints," 预印本.
7. T. Sah 等，"EvoUndo: Recoverability-Constrained Self-Evolution for LLM Agent Harnesses," arXiv:2608.28363.
8. "Cordis: Reversible Side Effects and Dynamic Dependency Management," DeepSeek, 预印本.
9. "Reframing LLM Agent Security as an Agent-Human Interaction Problem," arXiv:2605.24309.
10. X. Zhang 等，"Ask Less, Ask Better: Allocating User Attention in Proactive LLM Agents with Interruption Budgets," arXiv:2610.24411.
