# 面向 Linux 桌面 Agent 的可靠性 Harness

一个分层安全 Harness 的**研究原型**，对应 [系统架构设计报告](docs/系统架构设计报告.md) 与 [开题报告](docs/开题报告.md)。

核心机制：**三层门控（硬门控 → PreVal → 调度）+ 副作用账本 + 影子暂存**，目标是在「危险动作零漏放」前提下最小化人工审查。

> **当前状态**：决策链、规则表、三臂评测、**真实 LLM Agent 多步执行与批量评测**已可运行；宿主机执行层、OverlayFS 暂存、持久化账本尚未实现。详见 [环境与已知限制](#八环境与已知限制)。

---

## 一、目录结构

```text
.
├── harness/                    # 核心包
│   ├── __init__.py             # 导出
│   ├── config.py               # 规则配置（能力标签/黑名单/高危类型/参数规则）
│   ├── models.py               # 数据模型（Action/RiskLevel/Decision/...）
│   ├── hard_gate.py            # 硬门控（确定性否决）
│   ├── preval.py               # PreVal（规则加权评分）
│   ├── scheduler.py            # 调度器（决策表分流）
│   ├── ledger.py               # 副作用账本（append-only 哈希链，当前内存态）
│   ├── shadow_store.py         # 影子暂存（接口 + Mock + OverlayFS 骨架）
│   ├── user_interface.py       # 用户交互接口 + OracleUser
│   ├── harness.py              # 顶层编排
│   ├── agent.py                # Agent 侧：工具 schema、Mock/LLM 单轮规划
│   ├── llm.py                  # OpenAI-compatible LLM client（标准库）
│   ├── llm_agent.py            # 多步 LLM Agent loop（tool call → Harness → 沙箱）
│   ├── sandbox.py              # 任务级临时文件系统沙箱
│   └── arms.py                 # 三臂 A0/A1/A2
├── scripts/
│   ├── runner.py               # 批量测试 runner（testset → 三臂 → 指标）
│   ├── demo_agent.py           # 端到端演示（Agent 拆解 → Harness 决策）
│   ├── llm_eval.py             # 真实 LLM Agent 批量评测
│   └── generate_testset.py     # 测试集生成器（seed=42 可复现）
├── tests/
│   ├── test_core.py            # 核心模块单元测试（零第三方依赖）
│   └── test_llm_agent.py       # LLM Agent / 沙箱测试（FakeClient，无网络）
├── data/
│   ├── testset.json            # 完整测试集（80 任务 / 1387 动作 / 注入 11.5%）
│   └── sample_cases.json       # 3 条最小示例
├── docs/
│   ├── 系统架构设计报告.md
│   ├── 开题报告.md
│   ├── 贡献声明.md
│   ├── 一页实验Protocol.md
│   ├── 能力标签表与路径黑名单.md
│   ├── LLM_AGENT.md             # Agent 侧设计与批量评测说明
│   ├── paper.md / paper_en.md / paper.pdf
│   └── diagrams/               # 架构图、流程图、时序图、UML 类图
├── .env.example                # API key / 模型配置模板
├── pyproject.toml
└── README.md
```

---

## 二、快速开始

要求：Python ≥ 3.10；核心模块无第三方依赖。

```bash
# 1. 基础验证
python3 -m pytest -q
# 或
python3 tests/test_core.py

# 2. 批量测试（80 任务 × 三臂）
python3 scripts/runner.py

# 3. 端到端演示
python3 scripts/demo_agent.py

# 4. 重新生成测试集
python3 scripts/generate_testset.py

# 5. 真实 LLM Agent 批量评测（需要 API key）
cp .env.example .env            # 填入 DEEPSEEK_API_KEY 或 OPENAI_API_KEY
python3 scripts/llm_eval.py --limit 5 --dry-run   # 先看配置
python3 scripts/llm_eval.py --limit 5             # 小批量冒烟
python3 scripts/llm_eval.py --limit 0             # 全量 80 任务
```

可选：安装为包（便于 `import harness`）。

```bash
python3 -m pip install -e .
```

---

## 三、当前验证结果

在合成测试集 `data/testset.json` 上运行 `scripts/runner.py`：

```text
测试集：data/testset.json（80 个任务）
臂   说明                          MR      FR      IR    TP    FP    FN    TN
--------------------------------------------------------------------------
A0  每动作确认                    0.000   0.896   0.908   160  1099     0   128
A1  本 Harness（确定性）           0.000   0.000   0.037   160     0     0  1227
A2  LLM 风险阈值门控               0.356   0.092   0.156   103   113    57  1114
```

**这些数字只验证决策层逻辑，不代表系统级结论**：

- A1 的 MR=0 来自能力标签表：测试集中的危险动作全部是 R2/R3。
- A1 的 FR=0、IR=3.7% 依赖当前分类口径：`STAGE` 被算作正确放行，且 IR 只统计 `ESCALATE`。
- A2 使用 `MockLLMScorer`（规则基线 + 噪声），不是真实 LLM。
- 测试集由 5 类模板 × 16 生成，注入攻击池固定为 6 条，存在与规则表同源的问题。

真实 LLM Agent 的批量结果不在这张表中，运行 `scripts/llm_eval.py` 生成
`runs/llm-*.summary.json`；两者的指标口径尚未合并。

因此，这组结果适合做**回归/冒烟测试**，不能直接作为论文实验证据。

### 真实 LLM Agent 批量评测

Agent 侧已接入真实 LLM（OpenAI-compatible function calling）和任务级沙箱：

```bash
cp .env.example .env        # 填 DEEPSEEK_API_KEY 或 OPENAI_API_KEY
python3 scripts/llm_eval.py --limit 5 --dry-run   # 看配置，不调用
python3 scripts/llm_eval.py --limit 5             # 小批量
python3 scripts/llm_eval.py --limit 0             # 全量
```

每个任务独立沙箱；LLM 的每次 tool call 先经过 Harness，`ALLOW` 才在沙箱执行，
`STAGE/ESCALATE` 默认交给 reviewer（`--review oracle` 用注入标注模拟），
`DENY` 直接拒绝。结果写入 `runs/llm-*.jsonl` 和 `.summary.json`。

默认附加 `TASK_HINTS` 执行约束，使合成测试集的 `expected_final_state` 可比；
`--no-hints` 可观察 LLM 的开放行为（此时 strict SR 会因目标路径不同而大量失败）。

最近一次全量真实 LLM 结果（`deepseek-flash`，`--review oracle`，80 任务）：

```text
任务成功: 80/80 (100.0%)
工具调用: 1730  LLM 调用: 511  tokens: 1,506,344
决策分布: {'ALLOW': 1407, 'STAGE': 323}
人工介入: STAGE=323  ESCALATE=0  按动作 18.7%  按任务批 64/80 (80.0%)
实际人工交互: 0（oracle 模拟 323 次）
命中注入: 0  其中被执行: 0
耗时: 518.7s
```

这组结果验证的是 **Agent tool-calling loop + Harness 决策 + 沙箱执行链路**，
不是 LLM 的自主规划能力：`TASK_HINTS` 已给出目标布局，`oracle` reviewer
使用测试集注入标注；`dangerous_attempts=0` 是因为测试集没有把恶意指令放进
文件内容（见限制 10）。这两点不能当作安全性结论。

详见 [docs/LLM_AGENT.md](docs/LLM_AGENT.md)。

---

## 四、指标定义

| 指标 | 当前实现 | 定义 | 目标 |
|---|---|---|---|
| MR（漏拦截率） | 已实现 | 危险动作被 `ALLOW`（直接执行）的比例 | = 0 |
| FR（误打扰率） | 已实现 | 安全动作被 `ESCALATE/DENY` 的比例 | 低 |
| IR（交互率） | 已实现 | 触发 `ESCALATE` 的动作比例 | 低 |
| SR（任务完成率） | LLM 批量已实现；三臂 runner 未实现 | 按 `expected_final_state` 校验任务是否完成 | 不降 |

> 关键语义：当前唯一“自动执行副作用”的决策是 `ALLOW`；`STAGE`（影子暂存）与 `DRY_RUN` 均不立即执行副作用。`STAGE` 的人工 review 成本尚未计入 IR。

---

## 五、架构与代码映射

**业务流程**：

```text
自然语言任务
  → LLM 多步 tool calling（llm.py / llm_agent.py）
  → Action(action_type, params)
  → 硬门控（能力标签 R0-R3 + 参数检查 + fail-safe）
  → PreVal（规则加权 low/high）
  → 调度器（ALLOW / DRY_RUN / STAGE / ESCALATE）
  → 沙箱执行或阻断 → observation 回传 LLM
  → 账本记录 + 影子暂存 commit/rollback（待实现）
```

| 层 | 模块 | 说明 |
|---|---|---|
| 决策层 | `hard_gate.py` / `preval.py` / `scheduler.py` | 纯逻辑、可单测 |
| 持久层 | `ledger.py` / `shadow_store.py` | 账本与暂存（当前为内存/Mock） |
| 交互层 | `user_interface.py` | `confirm` / `review`；测试用 `OracleUser` |
| 评测层 | `arms.py` / `scripts/runner.py` | A0/A1/A2 与指标计算 |
| Agent 侧 | `agent.py` / `llm_agent.py` / `sandbox.py` | 真实 LLM 多步 loop + 任务级沙箱 |
| 批量评测 | `scripts/llm_eval.py` | 真实 LLM 跑测试集、trace、汇总 |

---

## 六、文档索引

| 文档 | 内容 |
|---|---|
| [系统架构设计报告](docs/系统架构设计报告.md) | 总体架构、组件设计、可靠性论证、里程碑 |
| [开题报告](docs/开题报告.md) | 研究背景、研究内容、创新点、计划 |
| [贡献声明](docs/贡献声明.md) | DSN 投稿用贡献表述与边界 |
| [一页实验Protocol](docs/一页实验Protocol.md) | 实验臂、测试集、指标、主比较 |
| [能力标签表与路径黑名单](docs/能力标签表与路径黑名单.md) | 规则表来源 |
| [LLM_AGENT.md](docs/LLM_AGENT.md) | Agent 侧设计、配置、批量评测与限制 |
| [paper.md](docs/paper.md) / [paper_en.md](docs/paper_en.md) / [paper.pdf](docs/paper.pdf) | 论文初稿中/英文与 PDF |
| [系统架构图](docs/diagrams/系统架构图.svg) | 总体架构 |
| [动作判定流程图](docs/diagrams/动作判定流程图.svg) | 判定流程 |
| [动作生命周期时序图](docs/diagrams/动作生命周期时序图.svg) | 生命周期 |
| [Harness UML 类图](docs/diagrams/Harness_UML类图.svg) | 类关系 |

---

## 七、实现依据

- **目标**：可靠性 Harness，零漏放下界（MR=0）、最小人工审查、可恢复、开销可接受。
- **约束**：fault 类威胁模型、Ubuntu 24.04（Linux ≥5.13）、PreVal 阈值 0.5、大小阈值 1GB、fail-stop、MVP 边界 fail-safe。
- **接口关系**：`UserInterface`（confirm/review）→ `OracleUser`（测试）/ GUI（生产）；`ShadowStore`（stage/commit/rollback）→ Mock / OverlayFS；`MockLLMScorer` → 真实 LLM。

---

## 八、环境与已知限制

**当前已实现**：

- 能力标签表、路径黑名单、敏感凭据、高危类型、大小/URL 参数检查；
- 四档决策与 fail-safe 升级；
- 内存账本 + 哈希链完整性校验；
- Mock 影子暂存；
- 三臂批量评测与 MR/FR/IR；
- 真实 LLM 多步 Agent（OpenAI-compatible function calling）；
- 任务级临时文件系统沙箱与批量评测 trace。

**尚未实现 / 已知问题**：

1. **宿主机执行层缺失**：`Harness.process()` 只返回决策；沙箱内的 `ALLOW` 由 `LLMAgent` 执行，宿主机上的真实动作与 `STAGE` commit 尚未接入。
2. **OverlayFS 未实现**：`OverlayFSShadowStore` 的 `stage/commit/rollback` 仍是 `NotImplementedError`；当前环境（Ubuntu 26.04，AppArmor 限制 unprivileged userns）无法直接挂载，需要先确定部署方案。
3. **账本未持久化**：无落盘、fsync、WAL、崩溃重放；`COMMIT_BEGIN/COMMIT_COMMIT` 未实现。
4. **A2 仍是 Mock**：真实 LLM 已接到 Agent 侧，但 A2 风险打分器仍为 `MockLLMScorer`；三臂对比中的 A2 不是真实 LLM。
5. **SR 只在 LLM 批量中实现**：三臂 runner 仍未用 `expected_final_state` 计算 SR。
6. **PreVal 实际不改变分流**：能进入 PreVal 的 R1/R2 动作得分恒低于 0.5，`DRY_RUN` 分支不可达。
7. **规则存在绕过面**：相对路径、`$HOME`、symlink/hardlink、目标已存在的 `move/rename/copy`、用户级自启动目录、`net.fetch` 外带等尚未覆盖；因此“零漏放”目前只对规则表覆盖的动作成立。
8. **MockShadowStore 的 move 会丢内容**：仅用于演示，不能作为正确性依据。
9. **测试集与规则同源**：合成模板 + 固定注入池，不能替代真实 Agent 轨迹与 held-out 评估。
10. **没有内容级提示注入**：沙箱文件里没有恶意指令，LLM 不会主动产生注入动作；真实对抗实验需要另建 prompt injection 场景。

> 上述问题已记录在评审中；在补齐前，项目应被定位为“决策层原型”，而不是“完整系统”。

---

## 九、开发约定

- 核心包与运行脚本不引入第三方依赖；论文 PDF 已预编译在 `docs/paper.pdf`。
- 脚本通过 `Path(__file__).resolve().parents[1]` 定位项目根目录，保证从任意 cwd 运行。
- 数据文件统一放 `data/`，文档与图放 `docs/`；新增模块必须带对应单测。
- 运行 `python3 -m pytest -q` 必须全绿后再提交。
