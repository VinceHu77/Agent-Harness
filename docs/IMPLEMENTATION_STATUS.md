# 实现进度与下一步（对照《系统架构设计报告》）

> 最近更新：2026-12-15
> 用途：记录当前实现边界，避免把设计目标当成已完成能力。

## 里程碑

| 里程碑 | 状态 | 说明 |
|---|---|---|
| M1 硬门控规则引擎 | ✅ 基本完成 | 能力标签、黑名单、敏感路径、高危类型、大小、URL、相对路径、`$HOME`、realpath/symlink、硬链接、目标已存在、跨 FS、用户级持久化入口 |
| M2 Landlock/seccomp | 🟡 部分完成 | 已有 `landlock.py` + `seccomp.py` + `run_confined`；`llm_eval` 默认开启 `--confined`（`--no-confined` 仅调试），overlay+confined 已用 1 个假 LLM 任务和 10 个真实 LLM 任务验证（Landlock: on）；seccomp 禁 exec/socket/mount/ptrace/kill/module/bpf；新增 `HostExecutor` 可在指定 root 上强制；此前 80 任务 overlay artifact 是 Landlock off 生成的，需重跑。 |
| M3 影子暂存 | ✅ 机制验证完成 | `PortableShadowStore` 已接 LLM 批量 review + journal 崩溃回滚；`OverlayFSShadowStore` 已在特权 Docker 容器中验证 mount/stage/逐动作 review/commit/rollback、`LLMAgent + OverlayShadow` 集成、stage/commit 崩溃恢复，以及 `llm_eval --overlay-shadow` 全链路（含真实 LLM 1/5/10/80 全量任务；80 任务 artifact 生成于默认 Landlock 之前，需用新默认重跑）；shadow 事务事件已镜像到 Ledger，且本地 journal 丢失时可由 Ledger 的 `SHADOW_*` 事件恢复；宿主无 CAP_SYS_ADMIN，不能直接挂载（提供容器验证脚本） |
| M4 PreVal + 调度器 | 🟡 部分完成 | PreVal 只保留 4 个对象状态特征（100MB–1GB 大小、mtime、用户敏感目录、进程占用），高危类型/系统路径/>1GB 交给硬门控；支持显式 root、score/band/reason 写入 trace/ledger；DRY_RUN 可达并输出 unified diff；R2 high 已升级 ESCALATE；当前 1387 动作测试集仍 0 个 high，`.world` 可触发；未做真实模拟执行 |
| M5 故障注入 + 评估 | 🟡 部分完成 | 有合成测试集和 MR/FR/IR；`--with-sr` 用沙箱 + OracleUser 算 SR；真实 A2 已跑全量 1387 动作（160 危险，带 Wilson CI）；`reliability_eval.py` 有开销/恢复；`injection_eval.py` 覆盖 7 个 F2 场景（含 base64/文件名/多轮/工具输出，两种模型），`fault_eval.py` 覆盖 F1/F3/F4 基础用例（10/10）；`LLMAgent(tool=...)` 已接 F3 端到端篡改钩子 |

## 已实现

- 硬门控：见 `harness/hard_gate.py`、`harness/config.py`。
- PreVal / Scheduler / Harness / Ledger / ShadowStore / UserInterface 模块。
- PreVal：中大型文件、mtime、用户敏感目录、进程占用（`/proc` 或可选 lsof）、high 阈值；支持显式 `root`；score/band/reason 写入 trace 与 Ledger；`Scheduler` 的 R1 high → DRY_RUN 可达；有 `data/preval_cases.json` 专项评测。
- 账本：哈希链、可选落盘 WAL/fsync、query、seen、recover、尾部截断；批量 review 记录状态事件。
- 交互：CLI reviewer、Web reviewer（localhost），并有 CLI/Web 端到端验证脚本。
- 影子暂存：Mock、PortableShadowStore（真实文件副本 + 逐动作 review + commit/rollback + journal 崩溃恢复，已接 `--portable-shadow`）；OverlayFSShadowStore 已在特权容器验证。
- Agent：真实 LLM function calling、多步 loop、沙箱执行、`STAGE` 批量 review、`ESCALATE` fail-stop。
- 指标：`runner.py` 的 `IR` 现为 `IR_action`（包含 `STAGE + ESCALATE`）；`llm_eval.py` 输出 `ir_action`、`ir_task`、`ir_batch`。
- 回归：`scripts/check_local.sh` 一键跑单测/三臂/故障/消融/恢复/overlay。
- 评估：`scripts/runner.py` 三臂 MR/FR/IR/SR（A2 可用 `--live-a2` 接真实 LLM）；`scripts/llm_eval.py` 真实 LLM 批量、SR、交互统计、CLI review 耗时、ledger；`scripts/injection_eval.py` F2；`scripts/fault_eval.py` F1/F3/F4；`scripts/ablation.py` A1 消融；`scripts/reliability_eval.py` 开销与恢复成功率。

## 明确未实现

1. 在真实 `$HOME` 上做小范围 host-root 实验（已有显式开关和安全确认）。
2. 宿主直接挂载 overlayfs；当前只在特权容器中验证，宿主无 CAP_SYS_ADMIN。
3. `UserInterface.review()` 的桌面 GUI；CLI 和本地 Web UI 已实现。
4. DRY_RUN（preview） 的真实模拟执行/结构化差异/确认执行；当前只有 unified diff 文本预览；定义见 [DRY_RUN.md](DRY_RUN.md)。
5. eBPF 级进程占用感知；当前默认 `/proc/*/fd`，可选 lsof 后端（`HARNESS_OCCUPANCY_BACKEND=lsof`）。
6. 更强/多轮注入、更弱模型、工具返回后篡改的 F3 链路。
7. 真人任务完成实验；SR 目前是 OracleUser 模拟。
8. 真实宿主 overlay 性能；容器 tmpfs 上的 stage/commit benchmark 已有（stage ~0.46ms，commit ~3.7ms）。
9. `MockShadowStore` 的 move 语义仍有 bug，仅用于演示。

## 下一步顺序

1. 有权限 VM/主机实际跑 `--overlay-shadow`。
2. 把真实宿主机工具进程放进 Landlock/seccomp。
3. GUI review（CLI 已有）。
4. 更强注入、弱模型、F3 工具链端到端。
5. 真人 review/SR 实验与 overlay 开销。
