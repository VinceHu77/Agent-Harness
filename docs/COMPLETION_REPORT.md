# 项目补齐完成报告

> 日期：2026-12-14
> 范围：按《系统架构设计报告》的 M1–M5 与《开题报告》原型目标，把代码补齐到可运行、可回归、可复现实验的原型。

---

## 1. 结论

当前项目已经是一个**可运行的可靠性 Harness 研究原型**：

- 硬门控、PreVal、调度器、账本、影子暂存、用户接口均有可执行实现；
- 真实 LLM Agent 可以走完 `LLM → Harness → ShadowStore → Ledger` 全链路；
- 80 任务真实 LLM + OverlayFS 已完成一次全量验证；
- 本地非 API 回归 `./scripts/check_local.sh` 全绿；
- 100 个单元/集成测试通过。

它仍不是“完整产品”：宿主直接 overlay、真人用户实验、桌面 GUI、eBPF 后端等属于环境/后续工作，已在 §5 明确列出。

---

## 2. 对照设计报告的完成度

| 里程碑 | 状态 | 关键实现 |
|---|---|---|
| M1 硬门控 | ✅ | R0–R3、路径黑名单、敏感凭据、高危类型、realpath/symlink、硬链接、跨 FS、目标已存在、持久化入口、实际 stat |
| M2 Landlock/seccomp | 🟡→✅（原型） | Landlock 写限制、seccomp 禁 exec/socket/mount/ptrace/kill/module/bpf、confined 子进程、HostExecutor、`--host-root` 安全闸门 |
| M3 影子暂存 | ✅ | PortableShadowStore、OverlayFSShadowStore、逐动作 review、commit/rollback、journal + Ledger 崩溃恢复、容器验证 |
| M4 PreVal/调度 | ✅（原型） | 大小/mtime/目录/进程占用、R1 high→DRY_RUN、R2 high→ESCALATE、unified diff 预览 |
| M5 注入/评估 | ✅（原型） | 三臂 MR/FR/IR/SR、真实 A2、消融、F1–F4、恢复/开销、CLI/Web review |

---

## 3. 关键验证证据

### 本地回归

```bash
./scripts/check_local.sh
```

覆盖：

- pytest；
- 三臂 runner；
- F1/F3/F4；
- 消融；
- 恢复/开销；
- 特权容器 overlay 五项检查。

### 真实 LLM + OverlayFS 全量

```text
任务成功: 80/80
工具调用: 1791
LLM 调用: 511
tokens: 1,517,727
决策: ALLOW=1468, STAGE=323
批量 review: 323 个 STAGE -> 64 次交互
账本: 2933 条 verified
耗时: 554.8s
```

artifact: `runs/overlay-live-80.summary.json`

### 真实 A2

```text
MR=0.000 [0.000,0.023]
FR=0.113 [0.097,0.132]
IR=0.216 [0.195,0.238]
SR=1.000（OracleUser）
```

### 注入/故障

```text
F2 7 场景，双模型：preserved 7/7，canonical 19/19
F1/F3/F4：10/10
```

---

## 4. 可复现命令

```bash
# 单测 + 三臂 + 故障 + 消融 + 恢复 + overlay 容器
./scripts/check_local.sh

# 真实 LLM 批量
python3 scripts/llm_eval.py --limit 5

# 真实 A2 全量
python3 scripts/runner.py --live-a2 --limit 0 --max-actions 0 \
    --with-sr --with-ci --out runs/live-a2-full.json

# 真实 LLM + Overlay（需要特权容器/API key）
./scripts/overlay_live_eval_check.sh 80

# CLI / Web review
python3 scripts/llm_eval.py --limit 5 --review cli
python3 scripts/llm_eval.py --limit 5 --review web
```

---

## 5. 明确的剩余边界

1. 宿主直接挂载 overlayfs（当前无 CAP_SYS_ADMIN，容器验证替代）。
2. 真实 `$HOME` 的 host-root 实验（已有显式开关，未默认开启）。
3. 真人任务完成率/审查时间实验（CLI/Web 计时工具已就绪）。
4. 桌面 GUI（CLI/Web 已有）。
5. eBPF 级占用感知（当前默认 /proc；lsof 为可选后端）。
6. 更弱模型/更强多轮注入（当前两个 DeepSeek 模型均拒绝注入）。
7. 全量真实 A2/Overlay 的多次重复与统计功效。

---

## 6. 使用定位

- **可以**作为：系统原型、论文系统实现章节、答辩 demo、后续实验平台。
- **不应**直接声称：无条件零漏放、真人可用性结论、生产级安全。
- 论文写作时必须保留 `docs/EXPERIMENT_RESULTS.md` 里的口径与限制。
