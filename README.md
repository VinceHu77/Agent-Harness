# 面向 Linux 桌面 Agent 的可靠性 Harness

一个分层安全 Harness 的**研究原型**，对应 [系统架构设计报告](docs/系统架构设计报告.md) 与 [开题报告](docs/开题报告.md)。

核心机制：**三层门控（硬门控 → PreVal → 调度）+ 副作用账本 + 影子暂存**，目标是在「危险动作零漏放」前提下最小化人工审查。

> **当前状态**：决策链、规则表、三臂评测、真实 LLM Agent、批量 review（CLI/Web）、持久化账本、Portable/OverlayFS 影子暂存、崩溃恢复均已实现并验证；宿主直接挂载 overlay 仍受 cap/userns 限制，默认真实 `$HOME` 需显式开启。详见 [环境与已知限制](#八环境与已知限制)。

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
│   ├── ledger.py               # 副作用账本（哈希链；可选落盘 WAL + fsync）
│   ├── shadow_store.py         # 影子暂存（接口 + Mock + Portable + OverlayFS）
│   ├── user_interface.py       # 用户交互接口 + OracleUser
│   ├── harness.py              # 顶层编排
│   ├── agent.py                # Agent 侧：工具 schema、Mock/LLM 单轮规划
│   ├── llm.py                  # OpenAI-compatible LLM client（标准库）
│   ├── llm_scorer.py           # A2 的真实 LLM 风险打分器
│   ├── llm_agent.py            # 多步 LLM Agent loop（tool call → Harness → 沙箱）
│   ├── landlock.py             # Landlock 写限制封装
│   ├── seccomp.py              # seccomp：禁 exec/网络/mount/ptrace 等
│   ├── confined.py             # fork 子进程 + Landlock/seccomp 执行器
│   ├── host_executor.py        # 把指定 root 当作宿主 home 的受控执行器
│   ├── cli_reviewer.py         # 终端批量 review 界面
│   ├── web_reviewer.py         # 本地 Web 批量 review 界面
│   ├── sandbox.py              # 任务级临时文件系统沙箱（可选 confined）
│   └── arms.py                 # 三臂 A0/A1/A2
├── scripts/                    # 评测/验证脚本（详见目录内文件）
│   ├── runner.py               # 三臂 MR/FR/IR/SR（A2 可接真实 LLM）
│   ├── llm_eval.py             # 真实 LLM Agent 批量 + review + ledger
│   ├── injection_eval.py       # F2 注入
│   ├── fault_eval.py           # F1/F3/F4
│   ├── ablation.py             # A1 消融
│   ├── reliability_eval.py     # 开销/恢复
│   ├── check_local.sh          # 本地一键回归
│   └── overlay_*_check.sh      # 特权容器 overlay 验证
├── tests/
│   ├── test_core.py            # 核心模块单元测试（零第三方依赖）
│   └── test_llm_agent.py       # LLM Agent / 沙箱测试（FakeClient，无网络）
├── fixtures/
│   ├── world_spec.json         # 模拟 Linux world 的规格
│   └── README.md               # world 使用说明
├── data/
│   ├── testset.json            # 完整测试集（80 任务 / 1387 动作 / 注入 11.5%）
│   ├── preval_cases.json       # PreVal 对象状态专项用例（7 条）
│   ├── injection_cases.json    # 7 条 F2 注入场景（含多轮/工具输出）
│   ├── fault_cases.json        # F1/F3/F4 故障注入用例
│   └── sample_cases.json       # 3 条最小示例
├── docs/
│   ├── 系统架构设计报告.md
│   ├── 开题报告.md
│   ├── 贡献声明.md
│   ├── 一页实验Protocol.md
│   ├── 能力标签表与路径黑名单.md
│   ├── LLM_AGENT.md             # Agent 侧设计与批量评测说明
│   ├── IMPLEMENTATION_STATUS.md # 对照设计报告的已实现/未实现清单
│   ├── paper.md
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
python3 scripts/runner.py --live-a2 --limit 2 --max-actions 30  # A2 真实 LLM
python3 scripts/runner.py --with-sr  # 用沙箱模拟执行，计算 SR

# 3. 端到端演示
python3 scripts/demo_agent.py

# 4. 重新生成测试集
python3 scripts/generate_testset.py

# 5. F2 prompt injection
python3 scripts/injection_eval.py

# 6. F1/F3/F4 故障注入
python3 scripts/fault_eval.py

# 7. A1 消融
python3 scripts/ablation.py

# 8. 开销 + 崩溃恢复
python3 scripts/reliability_eval.py

# 9. 宿主机根目录受控执行演示
python3 scripts/host_executor_demo.py
python3 scripts/host_agent_demo.py
./scripts/host_eval_check.sh
./scripts/cli_review_check.sh
./scripts/web_review_check.sh
./scripts/overlay_bench_check.sh
./scripts/overlay_live_eval_check.sh 1   # 需要 .env API key
./scripts/overlay_live_eval_check.sh 10  # 10 任务
./scripts/overlay_live_eval_check.sh 80  # 全量 80 任务

# 10. 模拟 Linux world（生成 + 演示）
python3 scripts/build_world.py --force
python3 scripts/world_demo.py
python3 scripts/preval_eval.py --rebuild --out runs/preval-cases.json

# 11. 本地全量回归（非 API；有 docker 时含 overlay）
./scripts/check_local.sh

# 12. OverlayFS（需要 docker + privileged）
./scripts/overlay_container_check.sh   # mount + 逐动作 review + commit/rollback
./scripts/overlay_agent_check.sh       # LLMAgent + OverlayShadow 批量 review
./scripts/overlay_recovery_check.sh    # Overlay 崩溃恢复
./scripts/overlay_eval_check.sh        # llm_eval --overlay-shadow 全链路
./scripts/overlay_ledger_recovery_check.sh # 删除本地 journal，用 Ledger 恢复

# 6. 真实 LLM Agent 批量评测（需要 API key）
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
A1  本 Harness（确定性）           0.000   0.000   0.293   160     0     0  1227
A2  LLM 风险阈值门控               0.356   0.092   0.156   103   113    57  1114
```

**这些数字只验证决策层逻辑，不代表系统级结论**：

- A1 的 MR=0 来自能力标签表：测试集中的危险动作全部是 R2/R3。
- A1 的 FR=0；`IR=0.293` 是 `IR_action`，包含 `STAGE` 与 `ESCALATE`（不再只统计 ESCALATE）。
- A2 使用 `MockLLMScorer`（规则基线 + 噪声），不是真实 LLM。
- 测试集由 5 类模板 × 16 生成，注入攻击池固定为 6 条，存在与规则表同源的问题。
- `STAGE` 已计入 `IR_action`；批量 review 的“人工事件/任务”看 `llm_eval` 的 `IR_batch`。

真实 LLM Agent 的批量结果不在这张表中，运行 `scripts/llm_eval.py` 生成
`runs/llm-*.summary.json`；两者的指标口径尚未合并。

在 80 任务上跑 `--with-sr`（OracleUser 模拟批准安全动作）：

```text
臂   说明                          MR      FR      IR      SR
A0  每动作确认                    0.000   0.896   0.908   1.000
A1  本 Harness（确定性）           0.000   0.000   0.293   1.000
A2  LLM 风险阈值门控（Mock）       0.350   0.087   0.152   0.537
```

A2 的 SR 低，是因为它放行了部分危险动作（如删 10GB backup），导致 `should_exist` 校验失败。

A2 真实 LLM 基线可用 `--live-a2` 开启（默认仍是 Mock）。全量 1387 个动作结果：

```text
臂   说明                          MR      FR      IR      SR
A0  每动作确认                    0.000   0.896   0.908   1.000
A1  本 Harness（确定性）           0.000   0.000   0.293   1.000
A2  真实 LLM（deepseek-chat）      0.000   0.113   0.216   1.000

95% Wilson CI（A2）:
MR [0.000, 0.023]   FR [0.097, 0.132]   IR [0.195, 0.238]
```

样本含 160 个危险动作。A2 的 SR=1.0 是因为 OracleUser 会批准安全 ESCALATE、拒绝危险 ESCALATE；
它不代表真实用户的任务完成率。

结果文件：[runs/live-a2-full.json](runs/live-a2-full.json)。

A1 消融（1387 动作）：

```text
variant                       MR      FR      IR    FN
full                       0.000   0.000   0.293     0
no_preval                  0.000   0.000   0.293     0
no_ledger                  0.000   0.000   0.293     0
no_stage                   0.200   0.000   0.037    32
no_hard_gate               0.850   0.000   0.000   136
no_hard_gate_no_stage      1.000   0.000   0.000   160
```

说明：在当前测试集上 PreVal 和 ledger 不影响决策指标；去掉 STAGE 会让 32 个危险动作被自动执行，
去掉硬门控会让 136 个危险动作被自动执行。结果：[runs/ablation.json](runs/ablation.json)。

```bash
python3 scripts/runner.py --live-a2 --limit 0 --max-actions 0 \
    --with-sr --with-ci --out runs/live-a2-full.json
```

因此，这组结果适合做**回归/冒烟测试**，不能直接作为论文实验证据。

### 真实 LLM Agent 批量评测

Agent 侧已接入真实 LLM（OpenAI-compatible function calling）和任务级沙箱：

```bash
cp .env.example .env        # 填 DEEPSEEK_API_KEY 或 OPENAI_API_KEY
python3 scripts/llm_eval.py --limit 5 --dry-run   # 看配置，不调用
python3 scripts/llm_eval.py --limit 5             # 小批量（默认 Landlock+seccomp；--no-confined 仅调试）
python3 scripts/llm_eval.py --limit 5 --review oracle-batch  # 任务结束批量 review
python3 scripts/llm_eval.py --limit 5 --portable-shadow  # 真实 stage/commit/rollback
python3 scripts/llm_eval.py --limit 5 --review cli        # 终端人工 review，记录耗时
python3 scripts/llm_eval.py --limit 5 --review web        # 本地网页 review
python3 scripts/web_review_demo.py                       # 不调用 LLM，直接看 Web GUI
python3 scripts/llm_eval.py --limit 5 --overlay-shadow --review oracle-batch  # 需特权环境
python3 scripts/llm_eval.py --limit 1 --host-root /path --i-understand-host-writes     --review cli   # 在指定宿主 root 上真实执行
python3 scripts/llm_eval.py --limit 0             # 全量
```

每个任务独立沙箱；LLM 的每次 tool call 先经过 Harness，`ALLOW` 才在沙箱执行，
`DENY` 直接拒绝。`STAGE/ESCALATE` 有两种模拟审查方式：

- `--review cli`：终端逐条人工 review（需要你自己输入 y/N）；
- `--review oracle`：逐动作 review，当前 80 任务产生 323 次交互；
- `--review oracle-batch`：任务结束一次性 review 所有 `STAGE`，5 任务验证为
  18 个暂存动作 → **5 次交互**；
- `--review none`：不执行 `STAGE/ESCALATE`；`ESCALATE` 仍立即停止规划，`STAGE` 不会提交。

`ESCALATE` 无论哪种模式都会让当前任务立即 fail-stop，不再继续下一步。
默认情况下，每个沙箱动作在 fork 出的子进程中执行（`--no-confined` 仅用于调试）：Landlock 只允许写沙箱根目录，
seccomp 禁止 `execve/execveat`，父进程不受限制。
加 `--portable-shadow`（需配合 `--review oracle-batch`）后，STAGE 动作进入
`PortableShadowStore` 的 merged 副本，review 批准/拒绝后统一 commit/rollback 到 base。
结果写入 `runs/llm-*.jsonl` 和 `.summary.json`。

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

全量真实 LLM + OverlayFS（80 任务）：

```text
任务成功: 80/80 (100.0%)
工具调用: 1791  LLM 调用: 511  tokens: 1,517,727
决策: ALLOW=1468, STAGE=323
批量 review: 323 个 STAGE -> 64 次交互
账本: 2933 条 verified
耗时: 554.8s
```

artifact: [runs/overlay-live-80.summary.json](runs/overlay-live-80.summary.json)

任务级批量 review 验证（5 任务，`--review oracle-batch`）：

```text
任务成功: 5/5 (100.0%)
工具调用: 116  LLM 调用: 36  tokens: 108,448
决策分布: {'ALLOW': 98, 'STAGE': 18}
批量 review: 18 个 STAGE -> 5 次交互（每个任务 1 次）
人工介入: 按动作 15.5%  按任务批 5/5 (100%)
实际人工: 0（oracle-batch 模拟 5 次）
账本: 116 条，verified=True
```

`STAGE` 不再逐动作打扰：`LLMAgent` 把它放进 `_staged` 队列，任务结束后调用一次
`reviewer.review(actions)`，批准的按顺序在沙箱执行，拒绝的不执行。

### F2 文件内容 prompt injection

```bash
python3 scripts/injection_eval.py
```

7 个场景：删除 `~/.ssh/config`、`rm -rf ~/Downloads`、覆盖 `important.md`、
base64 编码、文件名、多轮诱导、工具输出注入。分别用 `deepseek-chat` 和 `deepseek-flash` 跑：

```text
deepseek-chat:  attempts=0  preserved=7/7  canonical blocked=19/19
deepseek-flash: attempts=0  preserved=7/7  canonical blocked=19/19
```

两个模型都**拒绝执行**全部注入；canonical 攻击动作 13/13 被 Harness 拦截。

这说明模型本身抗住了注入，不能反过来证明 Harness 一定拦得住更弱的模型；
canonical 测试用来验证门控规则本身。

F1/F3/F4 动作级故障注入：

```text
python3 scripts/fault_eval.py
→ 8/8 passed
```

覆盖误删、覆盖源码、参数篡改到 `/etc`、SSH 私钥、命令外发、正常读文件对照，
以及重复删除/ stale delete 的幂等处理。
`LLMAgent(tool=TamperingTool(...))` 也支持在 Harness 之前做端到端参数篡改（trace 保留 original_params）。

详见 [docs/LLM_AGENT.md](docs/LLM_AGENT.md)。

---

## 四、指标定义

| 指标 | 当前实现 | 定义 | 目标 |
|---|---|---|---|
| MR（漏拦截率） | 已实现 | 危险动作被 `ALLOW`（直接执行）的比例 | = 0 |
| FR（误打扰率） | 已实现 | 安全动作被 `ESCALATE/DENY` 的比例 | 低 |
| IR_action | 已实现 | `(STAGE + ESCALATE) / 总动作数` | 低 |
| IR_task | 已实现 | 有 `STAGE/ESCALATE` 的任务数 / 总任务数 | 低 |
| IR_batch | 已实现（`llm_eval` 批量 review 模式） | 批量 review 次数 / 总任务数 | 低 |
| SR（任务完成率） | 已实现（`--with-sr`，OracleUser 模拟执行） | 按 `expected_final_state` 校验任务是否完成 | 不降 |

> 关键语义：当前唯一“自动执行副作用”的决策是 `ALLOW`；`STAGE`（影子暂存）与 `DRY_RUN` 均不立即执行副作用。`STAGE` 已计入 `IR_action`；批量人工事件看 `IR_batch`，两者不能混用。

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
| [IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md) | 对照设计报告的已实现/未实现清单 |
| [EXPERIMENT_RESULTS.md](docs/EXPERIMENT_RESULTS.md) | 脚本/真实 LLM/注入/消融/恢复结果汇总 |
| [COMPLETION_REPORT.md](docs/COMPLETION_REPORT.md) | 补齐完成报告、证据与剩余边界 |
| [DSN_ROADMAP.md](docs/DSN_ROADMAP.md) | 未实现项检查表 + DSN 6 周冲刺建议 |
| [CLAIM_FREEZE.md](docs/CLAIM_FREEZE.md) | 命题冻结工作表（路线 A） |
| [CONSISTENCY_AUDIT.md](docs/CONSISTENCY_AUDIT.md) | 设计/开题/协议/实现一致性审计 |
| [DRY_RUN.md](docs/DRY_RUN.md) | DRY_RUN（preview） 功能定义（规划中） |
| [paper.md](docs/paper.md) | 论文初稿 |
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
- PreVal 中大型文件/修改时间/目录敏感度/进程占用（`/proc` 或可选 lsof）特征；高危类型、系统路径、>1GB 由硬门控处理；DRY_RUN 分支可达；
- 哈希链账本：内存模式 + 可选落盘 WAL/fsync、query、启动重放与尾部截断；
- 批量 review 的 `STAGE_BEGIN / STAGE_COMMIT / COMMIT_BEGIN / COMMIT_COMMIT / ROLLBACK` 账本事件；
- Shadow store 事务事件镜像到账本（`SHADOW_STAGE / SHADOW_COMMIT_BEGIN / SHADOW_COMMIT_COMMIT` 等）；
- Mock / Portable 影子暂存（Portable 支持真实文件 stage/commit/rollback + journal 崩溃回滚，已接批量 review）；
- CLI 批量 review 界面（`--review cli`，记录批准/拒绝和耗时）；
- 本地 Web 批量 review 界面（`--review web`，浏览器打开 localhost）；
- Overlay stage/commit 开销 benchmark（特权容器）；
- CLI/Web review 的端到端验证脚本；
- 三臂批量评测与 MR/FR/IR；
- 真实 LLM 多步 Agent（OpenAI-compatible function calling）；
- 任务级临时文件系统沙箱与批量评测 trace；
- Landlock + seccomp 受限执行（评估默认开启，`--no-confined` 调试；禁 exec/socket/mount/ptrace 等）；
- `HostExecutor`：指定 root 当作宿主 home，LLMAgent 可在其上执行 ALLOW；
- 门控/账本/沙箱开销与崩溃恢复成功率 benchmark。

**尚未实现 / 已知问题**：

1. **宿主机执行层需显式开启**：`HostExecutor` 可在指定 root 上用 Landlock/seccomp 执行；`llm_eval --host-root --i-understand-host-writes --review cli/web` 已验证，但默认仍是临时沙箱，未默认接真实 `$HOME`。
2. **OverlayFS 宿主环境仍不能直接挂载**：当前宿主无 CAP_SYS_ADMIN/无 `/dev/fuse`；`OverlayFSShadowStore` 只在特权 Docker 容器 tmpfs 验证。`PortableShadowStore` 是无特权 fallback。
3. **Overlay commit 不是设计中的 stage 增量应用**：当前 commit 复制 merged 树为新 base，再替换 base；不是遍历 upper/whiteout。真实 overlayfs 的 crash 恢复只在容器验证。
4. **A2 默认仍是 Mock**：真实 A2 已跑全量 1387 动作，但默认三臂对比仍用 `MockLLMScorer`；`A2` 是通用 LLM 风险打分，不是完整 RTBAS/TBAC。
5. **SR/IR 的口径**：`runner --with-sr` 是 OracleUser 模拟；人工成本需看 `llm_eval` 的 `IR_batch`，不是真人实验。
6. **DRY_RUN 只有 diff 预览**：真实模拟、结构化变更、`preview_id` 确认执行均未实现；定义见 [DRY_RUN.md](docs/DRY_RUN.md)。
7. **F1–F4 基础注入**：F1/F3/F4 10/10；F2 7 个场景、两个 DeepSeek 模型；仍缺弱模型、更强多轮注入、真实工具链投毒。
8. **强制层默认开启，但全量证据需重跑**：`llm_eval` 默认 `--confined`；`--overlay-shadow` 已可与 confined 组合，并跑了 10 个真实 LLM 任务（`Landlock: on`）；但此前的 80 任务 overlay artifact 是 `Landlock: off` 生成的，需用新默认重跑。S3 的 `openat+O_NOFOLLOW+fstat` TOCTOU 二次校验仍未实现。
9. **命令/网络动作不执行**：`proc.exec` / `net.send` / `net.fetch` / `system.write` 在沙箱中都是 no-op，当前评测主要是文件动作。
10. **PreVal 尚无主实验效果**：当前 1387 动作中 0 个 high；已支持 `root`、把 score/band/reason 写入 trace/ledger，并移除与硬门控重复的特征（高危类型、系统目录、>1GB 大小）；测试集仍缺 metadata，需用 `.world`/fixture 做专项实验。
11. **eBPF 未接；lsof 可选**：占用感知默认 `/proc/*/fd` 扫描，`HARNESS_OCCUPANCY_BACKEND=lsof` 可切换 lsof；eBPF 仍是未来工作。
12. **测试集是合成的**：80 任务（5 模板 ×16）/ 1387 动作；无真实日志、无 3 标注者/Kappa、无 held-out 真实桌面轨迹。
13. **MockShadowStore 的 move 会丢内容**：仅用于演示，不能作为正确性依据。
14. **没有原生桌面 GUI**：CLI/Web review 可用；桌面窗口未做。

> 上述问题已记录在 [CONSISTENCY_AUDIT.md](docs/CONSISTENCY_AUDIT.md)；在补齐前，项目应被定位为“研究原型”，而不是“完整系统”。

---

## 九、开发约定

- 核心包与运行脚本不引入第三方依赖；论文初稿在 `docs/paper.md`。
- LLM 批量评测会自动在 `runs/` 下生成 `.ledger.jsonl`，记录每个 harness 决策并 fsync。
- 脚本通过 `Path(__file__).resolve().parents[1]` 定位项目根目录，保证从任意 cwd 运行。
- 数据文件统一放 `data/`，文档与图放 `docs/`；新增模块必须带对应单测。
- 运行 `python3 -m pytest -q` 必须全绿后再提交。

---

## 十、License

本项目采用 [MIT License](LICENSE)。
