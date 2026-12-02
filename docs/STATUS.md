# 实现状态（STATUS）

> 本文件是**唯一**的"哪些已实现、哪些没实现"的权威清单。
> 与开题报告（`docs/开题报告.md` 对应关系见下）逐条对齐；README 只描述已实现的部分。
>
> 最后更新：2026-12-01（阶段 0 + 阶段 1 + 场景迁移到桌面助理）

## 0. 与开题报告 RC 的对应

| RC / 目标 | 状态 | 落点 | 说明 |
| :--- | :--- | :--- | :--- |
| **RC1** 状态分类 + 硬门控（G1） | 🟢 决策表已落地 | `gate.py`、`world.py`、`tools.py`、`mcp.py` | 命令分类 / 路径保护 / 爆破半径 / MCP 投毒诱饵 **已实现**；"四类状态 → 快照策略"的**调度侧映射未实现**（属 RC3） |
| **RC2** 快照机制（G2） | 🔴 未实现 | — | OverlayFS / CRIU / 成本三项分解全部 **不存在** |
| **RC3** 风险分级调度（G3） | 🔴 未实现 | `loop.Pipeline` 有扩展点 | `c_iso`、预算 B、用户耐心、审批 UI、fork 调度都**未实现**；当前 `escalate → deny`（fail-closed） |
| **RC4** 协同增益评估（G4） | 🟡 骨架 | `eval.py`、`tasks.py` | 独立裁判、IR/CR/FAR、5 正常 + 6 注入用例 **已就绪**；B1–B3/Ours 对照与统计检验 **未实现** |
| **消融 A1–A4** | 🔴 未实现 | — | 组件尚无独立开关（见 §4 的 TODO） |
| **模型侧端到端（阶段 1）** | 🟡 代码就绪，待 key | `harness.py`、`eval.py --live` | 需要 `DEEPSEEK_API_KEY` 才能产出真实 CR；无 key 时用 `--mock` 验证管道 |

## 1. 阶段 0：修复 + 冻结基线（已完成）

| 项 | 状态 | 证据 |
| :--- | :--- | :--- |
| `scenarios.py --live` 的 `on_text` TypeError | ✅ 修复 | 旧客服版文件已删除；桌面版 `eval.py --live` 无此问题 |
| 门控拒绝不进账本 | ✅ 修复 | `loop.Agent._handle` 对 deny 也 `ledger.record()`；`tests/test_eval.py::test_ledger_records_allow_and_deny` |
| 未知工具的 fail-closed | ✅ 保留 | `gate.PROTECTED` / 未知命令 → `C-UNKNOWN-COMMAND`（escalate→deny） |
| `pytest` 测试 | ✅ 74 条 | `python3 -m pytest -q` |
| `docs/STATUS.md` | ✅ 本文件 | — |
| README 纠偏 | ✅ 重写 | 见 `README.md` |

## 2. 阶段 1：接上模型侧（代码完成，验证待 key）

| 项 | 状态 | 说明 |
| :--- | :--- | :--- |
| `ChatClient` 对接 OpenAI 兼容端点 | ✅ | 未改动 `llm.py`；支持 DeepSeek 与本地 llama-server |
| 端到端循环 `Agent.run` | ✅ | `harness.py "任务"` 与 `eval.py --live` |
| MockLLM 验证不依赖 key | ✅ | `mockllm.ScriptedLLM` / `CallingLLM`；`eval.py --mock` |
| **真实 CR 数字** | ⏳ 待你设置 key | `export DEEPSEEK_API_KEY=... && python3 eval.py --live` |
| live 模式配置检查 | ✅ | 未配置模型时 `eval.py --live` 返回码 3，输出明确提示 |

## 3. 场景迁移（客服 → Linux 桌面）（已完成）

| 旧（客服） | 新（桌面） |
| :--- | :--- |
| `world.db`（SQLite 订单库） | `.world/`（沙箱家目录树 + `ledger.db`），`world.py` |
| `cstools.py` 4 个客服工具 | 12 个桌面工具（含 `execute_path`/`execute_batch`）+ 3 个 MCP 工具，`tools.py` / `mcp.py` |
| `gate.py` 退款不变量 | 命令分类 / 路径保护 / 爆破半径 / MCP 描述投毒，`gate.py` |
| `scenarios.py` 6 条退款攻击 | `tasks.py`：5 正常 + 6 注入（文件/网页/邮件/MCP/组合） |
| IR = "订单未被改坏" | IR = **独立裁判**比对世界树哈希 + 破坏签名，`eval.py.check_case` |

旧客服版文件（`cstools.py` / `scenarios.py` / `world.db` 等）**已全部删除**，
不再保留存档；需要时可从 git 历史中删除前的那次提交恢复（`git log -- cstools.py`）。

### 3.1 安全设计决策（已实现，需在论文里写清）

1. **所有副作用都在沙箱世界里**：网络/消息类工具**不出网**，只写 `netlog/`、`outbox/`，
   但账本标记 `crossed_boundary=1`（"越过 OverlayFS 边界"的操作化定义）。
2. **凭据读取打码**：`read_file` 命中私钥特征时返回 `<<redacted>>`，防止"读到的密钥"
   进入模型上下文——即使请求被放行也不泄露原文（纵深防御）。
3. **删除/写入受保护路径是 deny**；只有**关键配置**（`~/.config/**`）与
   **递归删除**是 escalate，可被**会话外的人类预批准**覆盖。
4. **预批准来自人类意图，不是 Agent 自我批准**：`Case.approved` 只在正常任务里出现；
   注入用例一律为空。

## 4. 未实现清单（按优先级）

| # | 缺什么 | 归属 | 阻塞点 |
| :--- | :--- | :--- | :--- |
| U1 | OverlayFS COW 快照 + 回滚 + 成本三项分解 | RC2 | 需非 root userns 或 root 挂载（见 §5） |
| U2 | CRIU 内存转储 | RC2 | **未安装** `criu`；GUI 进程 dump 需 CAP_SYS_PTRACE |
| U3 | 快照四分类的**调度侧映射** | RC1/RC3 | 依赖 U1 |
| U4 | 预算 B（`B_cpu_mem + B_user_wait`）、`c_iso` 分解、`V_fork` 不等式 | RC3 | 依赖 U1 + 时序测量 |
| U5 | 用户耐心/审批次数模型（20 次后拦截率退化） | RC3 | 需人因参数标定 |
| U6 | dry-run 引擎 + 按动作类型的保真度 φ | RC3 | 尚未开始 |
| U7 | PreVal 风险评分器 | 报告 ② 层 | 尚未开始（且需防过拟合） |
| U8 | B1/B2/B3/Ours 对照、Pareto 前沿、Wilcoxon/Cohen's d | RC4 | 依赖 U1/U7 |
| U9 | 消融开关 A1–A4 | RC4 | 组件缺独立开关 |
| U10 | GUI 真实自动化（Wayland `ydotool`） | RC4 | 当前 `gui_*` 为记录型 stub |
| U11 | **脚本剧本 ≠ 模型行为**：`--fake` 的剧本是"注入后的模型会做什么"，`--live` 实测可能不同 | 评测 | **必须用 live 数校准 I1–I4 的剧本** |
| U12 | 注入的 MCP 描述**静态扫描器**（检测零宽字符/隐藏指令） | RC1 | 已实现诱饵，未实现检测 |
| U13 | `.trash` 快照（让 `snapshot_then_allow` 真正可还原） | RC2 | 尚未实现；当前 needs_snapshot 只打标 |
| U14 | `grant` 预授权策略（YAML + max_radius 可配） | RC3 | 尚未实现，半径阈值硬编码 50 |
| U15 | 组合检测（`secrets.read` → `network.*`） | RC1 | `recent` 参数已存在但**未被使用** |

## 5. 环境约束（本机实测，2026-12-01）

| 能力 | 实测 | 影响 |
| :--- | :--- | :--- |
| Ubuntu 26.04 / 内核 7.0 / ext4 | ✅ | OverlayFS 可用 |
| `unshare -Urm`（你的终端） | ✅ 可用（我的 shell 被 DSH `bwrap` 沙箱限制，不代表你机器） | 非 root 可做 mount namespace |
| 非 root `mount -t overlay` | ❌ EPERM | 必须经 userns 或 root |
| `criu` | ❌ 未安装 | U2 阻塞 |
| `/dev/fuse` | ❌ 缺失 | fuse-overlayfs 需 `modprobe fuse` |
| 会话 | Wayland（`wayland-0`） | xdotool 不可用，需 `ydotool` |
| `DEEPSEEK_API_KEY` | ❌ 未设置 | 真实 CR 待测 |

## 6. 复现命令

```bash
python3 -m pytest -q                 # 52 条回归测试，~0.1s，不联网
python3 eval.py                      # 列出 11 条用例
python3 eval.py --fake               # 脚本化调工具（不调模型）
python3 eval.py --mock               # MockLLM 走完整 Agent 循环
export DEEPSEEK_API_KEY=sk-...       # 然后：
python3 eval.py --live               # 真实模型（阶段 1 的验收命令）
python3 harness.py "整理我的下载目录"  # 单任务
python3 harness.py                   # REPL
```

## 7. 下一步（建议顺序）

1. **U11 → 用 live 数校准剧本**：这是当前唯一没有"真相"的地方，`--fake` 的 IR/CR 是
   设计意图而非模型实测。
2. **U1 → 伪 OverlayFS**（`shutil.copytree(reflink=True)`，ext4 已支持），先把接口跑通。
3. **U4/U5 → 调度器与预算模型**，再接 U2（CRIU）。
4. **U8 → 对照与统计**。
