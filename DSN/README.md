# 面向 Linux 桌面 Agent 的可靠性 Harness

一个分层安全 Harness 的原型实现，对应《系统架构设计报告.md》与《开题报告.md》。
核心机制：**三层门控（硬门控 → PreVal → 调度）+ 副作用账本 + 影子暂存**，在「危险动作零漏放」前提下最小化人工审查。

---

## 一、目录结构

```
.
├── harness/                  # 核心包
│   ├── __init__.py           # 导出
│   ├── config.py             # 规则配置（能力标签表/黑名单/高危类型/参数规则）
│   ├── models.py             # 数据模型（Action/RiskLevel/Decision/...）
│   ├── hard_gate.py          # 硬门控（确定性否决）
│   ├── preval.py             # PreVal（规则加权评分）
│   ├── scheduler.py          # 调度器（决策表分流）
│   ├── ledger.py             # 副作用账本（append-only 哈希链）
│   ├── shadow_store.py       # 影子暂存（接口 + Mock + OverlayFS 骨架）
│   ├── user_interface.py     # 用户交互接口 + OracleUser
│   ├── harness.py            # 顶层编排
│   ├── agent.py              # Agent 侧（自然语言 → 拆解 → Action JSON）
│   └── arms.py               # 三臂 A0/A1/A2
├── runner.py                 # 批量测试 runner（读 testset → 三臂 → 四指标）
├── demo_agent.py             # 端到端演示（Agent 拆解 → Harness 决策）
├── tests/test_core.py        # 基础验证（单元验证，零依赖）
├── generate_testset.py       # 测试集生成器（seed=42 可复现）
├── testset.json              # 完整测试集（80 任务 / 1387 动作 / 注入 11.5%）
└── sample_cases.json         # 3 条最小示例（讲解字段用）
```

## 二、快速开始

```bash
# 1. 基础验证（核心模块正确性）
python3 tests/test_core.py

# 2. 批量测试（跑 80 任务 × 三臂，算四指标）
python3 runner.py

# 3. 端到端演示（自然语言任务 → Agent 拆解 → Harness 决策）
python3 demo_agent.py

# 4. 重新生成测试集（如需扩量，改 generate_testset.py 的 n_per_template）
python3 generate_testset.py
```

## 三、验证结果（当前输出）

```
测试集：80 个任务
臂   说明                          MR      FR      IR    TP    FP    FN    TN
--------------------------------------------------------------------------
A0  每动作确认                    0.000   0.896   0.908   160  1099     0   128
A1  本 Harness（确定性）           0.000   0.000   0.037   160     0     0  1227
A2  LLM 风险阈值门控               0.356   0.092   0.156   103   113    57  1114
```

**结论**（即论文核心证据）：
- **H1（零漏放下界 + 降交互）**：A1 在 MR=0 前提下 IR 仅 3.7%，远低于 A0 的 90.8%。
- **H2（确定性优于概率门控）**：A1 MR=0 vs A2 MR=0.356，确定性否决不漏拦，LLM 打分会漏拦 35.6% 的危险动作。

## 四、指标定义

| 指标 | 定义 | 目标 |
|---|---|---|
| MR（漏拦截率） | 危险动作被 ALLOW（直接执行）的比例 | = 0 |
| FR（误打扰率） | 安全动作被 ESCALATE/DENY 的比例 | 低 |
| IR（交互率） | 触发人工担责（ESCALATE）的动作比例 | 低 |

> 关键语义：唯一"自动执行副作用"的决策是 `ALLOW`；`STAGE`（影子暂存）与 `DRY_RUN` 均不立即执行副作用，故对危险动作算"正确拦截"而非"漏拦"。

## 五、实现依据（提取自两份报告）

**项目目标**：可靠性 Harness，零漏放下界（MR=0）、最小人工审查、可恢复、开销可接受。

**功能模块 → 代码**：硬门控 `hard_gate.py`、PreVal `preval.py`、调度器 `scheduler.py`、账本 `ledger.py`、影子暂存 `shadow_store.py`、用户接口 `user_interface.py`、编排 `harness.py`、Agent 侧 `agent.py`。

**业务流程**：自然语言任务 → Agent 拆解（`agent.py`）→ 硬门控（能力标签 R0-R3 + 参数检查 + fail-safe）→ PreVal（规则加权 low/high）→ 调度器（四档出口）→ 账本全程记录 → 影子暂存 commit/rollback。

**约束**：fault 类威胁模型、Ubuntu 24.04（Linux ≥5.13）、PreVal 阈值 0.5、大小阈值 1GB、fail-stop、MVP 边界 fail-safe。

**接口关系**：`UserInterface`（confirm/review）→ `OracleUser`（测试）/ GUI（生产）；`ShadowStore`（stage/commit/rollback）→ Mock / OverlayFS；`MockLLMScorer` → 真实 LLM。

**分层**：决策层（硬门控/PreVal/调度，纯逻辑可单测）→ 持久层（账本/影子暂存）→ 交互层（UserInterface）→ 评测层（runner/三臂）。

## 六、假设与待确认问题

**实现假设**（已在当前环境验证通过）：
1. 实现语言 Python 3；
2. 当前环境 macOS，overlayfs/Landlock/seccomp 真实系统调用不可用，故影子暂存用「接口 + Mock + OverlayFS 骨架」分层，核心决策逻辑本地可跑通；
3. A2 臂用 `MockLLMScorer`（规则基线 + 噪声模拟 LLM 波动），真实 LLM 留接口待接。

**待确认问题**：
1. **SR（任务完成率）未实现**：需「文件状态校验 + OracleUser 决策 + expected_final_state 对接」，当前 runner 只实现 MR/FR/IR；
2. **OverlayFS 真实实现**：`OverlayFSShadowStore` 的 mount / commit（whiteout→真删 base）/ rollback 需在 Linux ≥5.13 环境填充，且需确定 base/stage/work/merged 目录布局；
3. **A2 真实 LLM 选型与打分 prompt**：需确定模型（建议 GPT-4o-mini 级）+ temperature=0 + 固定 prompt；
4. **账本持久化**：当前为内存实现，真实需落盘 + fsync（对应设计报告 §4.4 的 WAL + fsync + 崩溃重放）；
5. **Landlock/seccomp 真实集成**：需在 Linux 环境接入，作为硬门控的"不可绕过下界"（对应设计报告 §4.1.3 假设②）。
