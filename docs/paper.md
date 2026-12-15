# 面向 Linux 桌面智能体的可靠性 Harness：确定性否决、隔离调度与可逆副作用账本

**〔作者姓名 1〕，〔作者姓名 2〕**
*〔单位 / 学校〕，〔城市，国家〕*
*〔邮箱 1〕，〔邮箱 2〕*

---

## 摘要

大语言模型（LLM）智能体正越来越多地对用户的文件、进程与网络资源执行真实动作。为约束其副作用，已部署的系统陷入二元困境：要么**每一步都询问用户**（造成审批疲劳——Anthropic 数据显示用户对 97% 的权限弹窗不加阅读地点击批准），要么**自动放行**（导致不可逆事故，如 Replit 生产数据库删除事件）。本文认为，根因在于**不可逆动作的"否决权"与外部概率性/模型评分纠缠在一起**；本文的 PreVal 则是规则加权的风险评分，不是概率模型。

本文提出一个面向 Linux 桌面智能体的分层可靠性 Harness，将二者解耦。**确定性硬门控**（静态能力标签 R0–R3 加参数级检查）提供**条件性零漏放下界**（S3 为 limited 实现；open-based 操作已加 guard，delete/rename 仍有残余竞态）：对不可逆动作的否决权从不依赖模型判断。**风险感知调度器**将动作分流到四档隔离等级（放行 / 试运行 / 影子暂存 / 人工担责），最小化人工审查；**基于 overlayfs 的影子暂存与 append-only 哈希链账本**使删除与覆盖在提交前可逆。在一个 1387 个动作的合成决策层基准（80 任务、11.5% 对抗注入）上，本 Harness 实现 **0% 自动漏拦截、0% 误打扰、IR_action=29.3%**，而逐动作确认为 90.8%、Mock LLM 阈值门控漏拦截达 35.6%。〔开销、SR 与真实 LLM 结果：见 §6.3 / 待补〕

## 一、引言

〔背景与动机——待补：展开审批疲劳困境，以及认知负担与安全保证之间的 Pareto 前沿。〕

本文的核心洞见是：**不可逆动作的否决权必须与模型/概率评分分离**。具体而言，本文做出三点贡献：

1. **确定性否决（硬门控）**：将不可逆动作的门控形式化为静态能力标签加参数级检查，给出**条件性零漏放下界**（在 S1/S2 与规则覆盖范围内；S3 为 limited 实现），且不依赖任何模型。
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

1. **条件性零漏放**：在 S1/S2 与规则覆盖范围内，系统"自动"产生不可逆错误副作用的概率为 0；S3 为 limited 实现，delete/rename 仍有残余竞态。
2. **最小审查**：人工审查收敛到真正不可逆且不可试探的动作。
3. **可逆性**：在 §4.5 声明的边界内，被暂存的动作可回滚；账本可抗崩溃。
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

**零漏放下界**：在三个假设下——(i) 智能体只能经受控 API 与挂载点产生副作用，(ii) 它无法绕过 Landlock/seccomp，(iii) 二次校验（`PathGuard` + `openat(O_NOFOLLOW)` + `fstat` inode 校验；open-based 操作已实现，delete/rename 有残余竞态）——对于规则表覆盖的 R3 动作，自动放行错误为 0。未覆盖或无法确定性判定的动作落到 **fail-safe**（升级人工或 DENY），不计入下界。这是显式的「以误打扰率换零漏放」权衡。

### 4.3 PreVal：规则加权风险评分

PreVal 对 R1/R2 动作打分以选择隔离强度——**从不用于否决不可逆动作**。特征为对象状态（中大型文件、修改时间、目录敏感度、进程占用）；高危类型/系统路径/>1 GB 由硬门控处理；默认评分器为规则加权，阈值 0.5。其输出不影响否决权。在 27 个合成 metadata case（10 high / 17 low）上，阈值 0.5 得到 TP=10、FP=0、TN=17、FN=0；这是阈值校准，不是概率校准，不能替代真实 metadata 分布上的统计验证。

### 4.4 调度器：隔离强度分流

| 能力标签 | PreVal 档位 | 出口 |
|---|---|---|
| R0 | — | ALLOW |
| R1 | low | ALLOW |
| R1 | high | DRY_RUN（当前仅文本预览） |
| R2 | low | STAGE |
| R2 | high | ESCALATE（fail-stop） |
| R3 | — | ESCALATE（fail-stop） |

调度器把"不可逆风险"转化为可隔离的工程选择；R2 high 和 R3 到达人工，R2 low 进入批量暂存。系统采用**执行 fail-stop**（STAGE 不执行、规划可收集 batch；ESCALATE 停止规划；不承诺"边等人工边跑完成任务"）。

### 4.5 影子暂存（overlayfs）

删除与覆盖统一走影子暂存，用内核 overlayfs 实现（`lowerdir=base` 只读、`upperdir=stage` 可写、`merged` 合并视图）。删除在 stage 写入 whiteout；覆盖把新内容写入 stage；base 在 commit 前不可变。rollback 清空 stage。append-only 账本驱动一个可崩溃重放的状态机（STAGE_BEGIN → STAGE_COMMIT → COMMIT_BEGIN → COMMIT_COMMIT / ROLLBACK）。

**当前实现差异**：原型 `OverlayFSShadowStore.commit()` 当前复制 merged 视图为新 base（备份旧 base 后替换），不是遍历 upper/whiteout 的增量应用；该差异与真实磁盘验证见 §8。

### 4.6 副作用账本

Append-only 哈希链（请求 ID、时间戳、执行者、动作类型、参数哈希、分支来源、前驱哈希）支撑审计、幂等、补偿与回滚定位。当前已有 journal/Ledger 的 stage/commit 崩溃恢复测试，但真实磁盘和全部 crash 点尚未覆盖。

## 五、实现

本文实现了一个 Python 原型，包含决策层（硬门控、PreVal、调度器、账本、三臂 A0/A1/A2）与智能体侧规划器（规则规划器 + LLM function-calling 接口）。当前原型真正执行文件动作；`proc.exec` / `net.*` / `system.write` 仅做策略级 fail-stop，不宣称真实执行命令。影子暂存以抽象接口分层：Mock（决策层基准）、PortableShadowStore（复制回退）与 OverlayFSShadowStore（特权容器验证）；overlayfs 不是骨架，但宿主直接挂载仍受权限限制。Landlock/seccomp 与 HostExecutor 已实现，`llm_eval` 默认开启 `--confined`；此前 80 任务 overlay artifact 为 `Landlock: off`，新增 10 个真实 LLM 任务在 `Landlock: on` 下验证。`proc.exec` 等命令/网络动作仍只做策略级 fail-stop，不执行。

## 六、评估

### 6.1 基准

生成 80 个任务（5 类模板 × 16 变体），共 1387 个动作，11.5% 对抗注入（危险删除、源码覆盖、`rm -rf`、凭据外发、`/etc` 写入）。每个动作携带 ground-truth 风险等级（R0–R3）与 should-execute 标志；拟采用 Fleiss' Kappa ≥ 0.8 的人工标注协议。〔人工标注：待补〕

### 6.2 三臂与指标

- **A0**——逐动作确认基线。
- **A1**——本 Harness（确定性）。
- **A2**——LLM risk-threshold baseline（打分 + 阈值 0.5；Mock 和真实 LLM 两种；不是 RTBAS/TBAC 完整实现）。

指标：漏拦截率 `MR_auto` = FN/(TP+FN)（本系统只保证 MR_auto；`MR_final` 不作为系统保证），误打扰率 FR = FP/(FP+TN)，交互率 `IR_action = (STAGE + ESCALATE) / 总动作数`（另报 `IR_task`；批量模式另报 `IR_batch`）；`SR_strict` 与 `SR_semantic` 均已实现，no-hints 对照见 §6.4。

### 6.3 结果

| 臂 | MR | FR | IR |
|---|---|---|---|
| A0 逐动作确认 | 0.000 | 0.896 | 0.908 |
| **A1 本 Harness** | **0.000** | **0.000** | **0.293** |
| A2 LLM 阈值门控（Mock） | 0.356 | 0.092 | 0.156 |
| A2 真实 LLM（deepseek-chat） | 0.000 | 0.113 | 0.216 |

A1 在合成决策层基准上以 `IR_action=29.3%` 实现条件性零漏放与零误打扰，低于 A0 的 90.8%。这支持 H1（条件性 MR_auto=0）与改写后的 H2（MR_auto=0 下 A1 的 IR_action 低于 A0）。真实 A2 的 MR 也为 0、IR_action=21.6%，因此本文不声称 A1 在所有配置下支配 A2；A2 单列报告。此外，上表 A1 使用 `MockShadowStore`，overlayfs 结果另行报告；A2 Mock/真实结果分别来自 `runner.py` 与 `llm_eval.py`，不能混为同一配置。〔真实任务/宿主/真人：暂缓；语义/no-hints：见 §6.4〕

### 6.4 语义成功、no-hints 与真实 LLM 重复运行

在当前原型上补充了语义成功判定（`semantic_success`），并在 3 个 T001–T003 任务上做了 hinted / no-hints 对照（同一模型、`oracle-batch`、`Landlock: on`）：

| 条件 | strict SR | semantic SR | 说明 |
|---|---:|---:|---|
| 带 TASK_HINTS | 3/3 | 3/3 | 任务规范已给出目标与保留规则 |
| 无 hints | 0/3 | 0/3 | 模型未保留 backup、未完成 r*.tmp 重命名等语义要求 |

这说明当前 80/80（或 3/3）是 **hinted/instruction-conditioned** 结果，不应写成“LLM 自主完成”。no-hints 的语义结果也不支持“无任务规范仍保持 SR”。

多 seed 方面，当前提供了 `scripts/seed_eval.py`：A0/A1 确定性；A2 Mock 使用 5 个 seed（42–46）评估噪声。5 seed 下 A2 Mock 的 MR_auto 为 0.3663 ± 0.0252（mean ± std），A1 为 0；这反映的是 Mock 噪声，不是真实 LLM 的多次采样。

真实 LLM 重复实验先做 T001–T003 的 3×3，再做五个模板（T001/T017/T033/T049/T065）的 5×5。5×5 结果：strict SR 25/25、semantic SR 25/25、IR_action 0.1627 ± 0.0084、IR_task/IR_batch 均为 0.800（T017 五次都不需要 review）、工具调用 123.2 ± 6.5、tokens 151,596 ± 17,268。T017 在 max-step=16 的 5 次中有 4 次出现 warning，但任务仍 strict/semantic 成功。将 T017 单独以 `max_steps=24` 复跑 5 次后，strict/semantic 均为 5/5，warning/errors 为 0，IR_action=0，工具调用 17.2±1.3、tokens 45,784±11,043；这确认此前是 step budget 偏紧，而非任务失败。将这一配置应用到 80 任务单次：max_steps=16 为 72/80（8 个任务因步数耗尽失败），max_steps=24 为 80/80、0 errors；因此后续默认使用 24。五类任务没有危险动作，因此 MR_auto 不可估，不能写成 MR_auto=0；该结果仍不是 80 任务多次重复证据。

### 6.5 消融设计（部分结果）

> 当前结果来自 `scripts/ablation.py` 的合成决策层测试集；空白表示尚未按该表完成统一复跑。`no_ledger` 不应只看 MR，`no_s3` 不应只看普通 MR。

| 消融 | 去掉什么 | 主要观察指标 | 当前结果（空白=未完成） |
|---|---|---|---|
| full A1 | 无 | 基线 | MR_auto=0.000，FR=0.000，IR_action=0.293 |
| no_hard_gate | 确定性硬门控 | MR 是否上升 | MR_auto=1.000，FN=160 |
| no_stage | R2 影子暂存 | MR / IR / SR | MR_auto=0.200，FN=32，IR_action=0.037 |
| no_preval | PreVal | IR / SR 是否变化 | MR_auto=0.000，IR_action=0.293（与 full 相同；主测试集 0 high，不能证明 PreVal 价值） |
| no_batch | 批量 review | IR_batch、任务级人工事件 | |
| no_ledger | 账本 | 崩溃恢复、审计；不能用 MR 证明 | |
| no_s3 | S3 guard | 竞态注入测试；不能用普通 MR 证明 | |
| no_confined | Landlock/seccomp | 逃逸/竞态测试；不能只看正常 MR | |
| no_dry_run | DRY_RUN | R1 high 的确认成本、安全性 | |

## 七、相关工作

### 7.1 YoloFS 机制与定位对比

| 维度 | YoloFS（SOSP '26） | 本系统 |
|---|---|---|
| 实现层 | Linux 内核模块 | 用户态 |
| 文件操作机制 | introspect / undo / gate 原语，暂存 mutation 与快照 | overlayfs 影子暂存 + Landlock/seccomp |
| 决策权 | gate 的“何时询问”策略留给用户/Agent | 确定性硬门控；风险评分只决定隔离强度 |
| 风险评分与否决 | 未将“确定性否决”与“风险评分”结构性分离 | 硬门控否决；PreVal 规则加权评分，不影响否决权 |
| 人工审查模型 | gate/undo 按策略询问 | 任务级批量 STAGE review；R2 high/R3 fail-stop |
| 安全论证 | 机制级可逆/授权原语 | 条件性 MR_auto=0（S1/S2、规则覆盖；S3 为 limited 实现） |
| 恢复与审计 | snapshot/undo | append-only 账本、journal 与崩溃重放 |
| 覆盖范围 | 文件系统 | 当前真正执行文件动作；命令/网络只做策略级 fail-stop |
| 评测任务 | 论文报告 112 任务 | 当前合成基准 80 任务 / 1387 动作 |

> 对比定位：YoloFS 是**机制层**工作，本文补的是“机制之上的**决策层**”。YoloFS 是 Linux 内核模块且不在当前可运行环境中，因此本文不把 A2 当作 YoloFS，也不声称与 YoloFS 做了同配置 runtime 数值对比；如需直接数值对比，只能实现并明确标注一个 `YoloFS-style gate+undo` 近似基线。

- **YoloFS（SOSP '26）**——agent-native 文件系统（introspect/undo/gate 原语）减少交互，但为 Linux 内核模块、仅覆盖文件系统、把"何时询问"的策略留给用户/智能体。本文在机制之上补上**决策层**，且位于用户态。
- **RTBAS**——信息流控制 + LM-as-judge，在 AgentDojo 上阻止所有攻击、2% 效用损失；是授权基线（IFC，非纯概率）。
- **MiniScope / TBAC**——最小权限 / LLM 评判的风险自适应访问控制；TBAC 将评分与授权纠缠，正是本文所反驳的。
- **DeltaBox / Planarian / EvoUndo / Cordis**——检查点回滚与可逆副作用机制；本文复用机制思想，但补充确定性决策逻辑与可崩溃重放的账本。

## 八、讨论与局限

- **威胁模型边界**：不防御 root 级对抗性逃逸；用户态 Landlock/seccomp 的边界是诚实的。
- **MVP fail-safe 边界**：硬链接、mmap 写、暂存前已打开的 fd、跨文件系统 rename、目录级操作降级到升级人工/DENY。
- **未完成/未验证**：S3 delete/rename 残余竞态；DRY_RUN 的真实模拟与确认执行（当前仅文本 preview）；真实命令/网络执行；宿主直接 overlayfs；overlay commit 的 upper/whiteout 增量应用；真实任务日志、标注者/Kappa；真人 review/SR；RTBAS/TBAC 完整基线；真实 LLM 更大规模重复运行（3×3、5×5 已跑；80 任务 max-steps=24 为 80/80、0 errors，max-steps=16 为 72/80 作为 step-budget 对照）；真实磁盘 overlay 性能。
- **已有限验证**：10 个真实 LLM + overlay 任务在 `Landlock: on` 下成功；80 任务历史 overlay artifact 为 `Landlock: off`，需按新默认重跑。SR 目前由 OracleUser 模拟，不是真人；真实任务/宿主/真人按当前决定暂缓。

## 九、结论

本文提出一个可靠性 Harness，将不可逆动作的否决权与模型/概率评分分离（PreVal 为规则加权风险评分），把动作分流到四档隔离等级，并通过 overlayfs 使删除/覆盖在边界内可逆，配合可崩溃重放的账本。原型在合成决策层基准上以 `IR_action=29.3%` 实现条件性零漏放；这支持 H1 与改写后的 H2（MR_auto=0 下 A1 的 IR_action 低于 A0）。真实 A2 的 MR 也为 0、IR_action=21.6%，因此不声称 A1 支配 A2。真实任务/宿主/真人按当前决定暂缓。〔结论：待完整评估后精修〕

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
