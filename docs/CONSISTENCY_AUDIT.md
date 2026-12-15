# 设计报告 / 开题报告 / 相关文档 / 实现一致性审计

> 日期：2026-12-15
> 审计对象：`系统架构设计报告.md`、`开题报告.md`、`贡献声明.md`、`一页实验Protocol.md`、
> `能力标签表与路径黑名单.md`、`IMPLEMENTATION_STATUS.md`，以及 `harness/`、`scripts/`、`data/`。
> 当前测试：100 passed；已有真实 LLM + Overlay 80 任务结果（oracle-batch 模拟审查）。
> 注：§1/§2 是 2026-12-15 修复前的审计基线；已按用户决定修复 C1–C5，见 §7。

---

## 0. 结论

两份主文档的**总体架构方向是一致的**（确定性否决 + PreVal + 调度 + overlayfs 影子暂存 + 账本；用户态、无自研内核模块）。

但目前有 **约 12 处跨文档/实现不一致**，其中 5 处属于“如果现在投稿会被直接问穿”的问题：

1. **fail-stop 语义**：设计说不“边等边跑”，协议却写“任务不阻塞”，代码又让 STAGE 继续规划；
2. **PreVal 的本质**：文档说“概率风险评分/allow-warn-deny”，代码是**确定性规则加权 + low/high**；
3. **IR 公式**：开题/Protocol 写 `(TP+FP)/|A|`，这不是人工交互率；
4. **Landlock/seccomp 默认是否开启**：设计假设 A2 依赖强制层，但主实验和 80 任务 overlay 都是 `Landlock: off`；
5. **R2 high 的出口**：设计表写“暂存（必要时升级人工）”，代码是 `ESCALATE`，用户 claim 又写“R2 批量 review”。

**需要修复。** 但修复前要先做几个“口径选择”，不能只改字。

---

## 1. 文档之间的冲突

| ID | 位置 | 冲突 | 严重度 | 建议 |
|---|---|---|---|---|
| C1 | 设计 §1.1、§4.5 vs Protocol H3 | 设计：需人工时 **fail-stop，不承诺边等边跑**；Protocol：**A1 等待人工时任务不阻塞 / SR 不降** | 高 | 冻结“execute fail-stop”语义；见 §3.1 |
| C2 | Protocol §A1/§6 vs 设计/贡献声明 | Protocol 仍写 **FUSE / fork 暂存 / eBPF**；设计与贡献声明已定稿为 **overlayfs，不用 fork/FUSE** | 高 | 删除 Protocol 中 FUSE/fork，改成 overlay/Portable；eBPF 作为未来项 |
| C3 | 开题摘要/§5 vs 设计 §4.2 | 开题写 PreVal 是 **概率风险评分/allow-warn-deny**；设计 §4.2 自己又写“规则加权”，输出 **low/high** | 高 | 统一为“规则加权风险评分，输出 low/high”；不要叫概率模型 |
| C4 | 开题 §6.3、Protocol §3 vs 实现 | `IR=(TP+FP)/|A|` 把“被拦截 + 误报”当成交互率，公式不成立；代码 `runner` 用 ESCALATE/total，`llm_eval` 用 batch | 高 | 定义 IR_action / IR_task / IR_batch，分别报告 |
| C5 | 设计 §4.3 表 vs `scheduler.py` | 设计 R2 high：“暂存（必要时升级人工）”；代码 R2 high：`ESCALATE` | 高 | 二选一并统一设计、代码、claim；见 §3.2 |
| C6 | 开题 §6.1 vs 贡献声明 §假设 | 开题用 A0/A1/A2 表示**实验臂**；贡献声明的假设标签原与实验臂 A 系列混用，现统一为 S1–S3 | 中 | 假设改 S1–S3；A0–A2 只留给实验臂 |
| C7 | 开题 §6.1 vs 代码 A2 | 开题把 A2 说成 RTBAS/TBAC 式；当前 `LLMRiskScorer` 是通用 LLM 风险打分，不是 RTBAS/TBAC | 中 | 改称“LLM risk-threshold baseline”；不要暗示实现了 RTBAS/TBAC |
| C8 | 开题 §6.2 vs 当前 testset | 开题：真实操作日志 + 合成混合、3 名标注者、Fleiss Kappa ≥ 0.8；当前：5 模板 ×16 的合成集，无真实日志/标注/Kappa | 高 | 二选一：补真实日志 + 标注，或把论文主张降为 synthetic benchmark |
| C9 | 开题 §5/§6.2 vs 代码 | 开题包含“命令执行”任务；当前 `Sandbox` 中 `proc.exec` / `net.send` / `net.fetch` / `system.write` 均为 no-op（不执行） | 高 | 明确 scope 为文件动作；或实现受控命令执行并重跑评测 |
| C10 | 设计 §5 vs 实现 | 设计列 eBPF 做进程占用感知；当前只看 `/proc/*/fd` 或参数 `in_use` | 中 | 文档改为 `/proc` 现状；eBPF/lsof 列为未来工作 |
| C11 | 设计 §4.1.3 假设 S3 vs 代码 | 设计要求 `openat(O_NOFOLLOW)+fstat` 消除 TOCTOU；代码没有实现 | 高 | 实现并加竞态测试，或显式降为“未验证假设” |
| C12 | 设计 §4.5/§4.1.3 vs `shadow_store.py` | 设计：commit 遍历 stage 的 whiteout/修改应用；代码：把 merged 树整体复制为新 base | 高 | 更新设计为“merged 树快照 commit”，或实现真正的 stage 增量应用 |
| C13 | 设计 §4.1.3/§5 vs 运行配置 | 设计把 Landlock/seccomp 当作 A2 强制层；`llm_eval` 默认 Landlock off，80 任务 overlay 也是 `Landlock: off` | 高 | 主实验加 Landlock；允许/验证 overlay+confined 组合；否则不能声称 A2 |
| C14 | 开题 H1–H4 vs 现有结果 | H1 需真实 IR、H2 需 A1 比 A2 漏拦更低、H3 需完整恢复、H4 需 <5% 开销；当前证据不足/不满足 | 高 | 逐项补实验；H2 目前不能支持（A2 真实全量 MR 也为 0） |
| C15 | 设计 §4.2 vs 当前效率 | PreVal 在 1387 动作中 **0 个 high**，消融 no_preval 无差异 | 中 | 见 PREVAL 专项；要么补 metadata 实验，要么降级为可选优化 |

---

## 2. 不是“冲突”，但必须承认的实现缺口

| ID | 缺口 | 现状 | 优先级 |
|---|---|---|---|
| G1 | S3 TOCTOU 二次校验 | 未实现 | P0 |
| G2 | 真实内核强制 | 默认 `--confined` 关闭；overlay 与 confined 目前互斥 | P0 |
| G3 | 命令/网络执行 | `proc.exec`、`net.send`、`net.fetch`、`system.write` 都是 no-op | P0（若保留 command 主张） |
| G4 | 真实测试集/标注 | 当前合成 80 任务 / 1387 动作；无 3 标注者/Kappa | P0 |
| G5 | 真实人工 review/SR | 只有 oracle-batch 模拟；Web/CLI 工具已有 | P0（若声称 IR/SR） |
| G6 | 宿主直接 overlay | 特权容器 tmpfs 验证；宿主无 CAP_SYS_ADMIN | P0（若声称真实桌面） |
| G7 | 真实 A2 对比基线 | `LLMRiskScorer` 是通用打分，不是 RTBAS/TBAC | P1 |
| G8 | Overlay commit 增量实现 | 当前复制 merged；不是遍历 upper/whiteout | P1 |
| G9 | eBPF/lsof | `/proc` 扫描；无 lsof/eBPF 后端 | P1 |
| G10 | PreVal 有效性 | 未触发 high；未记录 score/band/reason 到 trace/ledger；路径 root 未统一 | P1 |
| G11 | 多模型/弱模型/更强注入 | 只有 DeepSeek 两个模型；F2 7 场景 | P1 |
| G12 | 桌面 GUI | CLI/Web review 有；原生桌面窗口没有 | P2 |
| G13 | 真实磁盘 overlay 开销 | 容器 tmpfs 数字，不是真实磁盘 | P2 |
| G14 | 合并真实任务与 H1–H4 统计 | 无 3–5 seed、无显著性、无真实用户 | P0/P1 |

---

## 3. 必须先做的口径决定

### 3.1 fail-stop 到底怎么定义

当前代码：

```text
STAGE：动作不执行，但 LLMAgent 继续规划，任务结束批量 review
ESCALATE：立即 fail-stop
```

设计报告写“遇到需人工的动作 fail-stop”，又写“R2 任务 fail-stop，等批量 review”，这是两个不同语义。

建议冻结为：

```text
执行 fail-stop：STAGE/ESCALATE 都不自动执行；
规划可继续收集 batch；
ESCALATE 立即停止规划；
任务在未 review 前不提交；
不承诺“等待人工时继续推进并完成任务”。
```

如果坚持“遇到 STAGE 就停止规划”，批量 review 就退化为每个任务只有 1 个 STAGE，和“批量”卖点冲突。  
**因此建议采用“执行 fail-stop、规划可继续”的定义**，并修改设计/开题/Protocol 中“任务不阻塞”的表述。

### 3.2 R2 high 到底走 STAGE 还是 ESCALATE

必须二选一：

| 选择 | 设计/claim | 代码 | 影响 |
|---|---|---|---|
| A | R2 high → STAGE | 改回 STAGE | R2 全批量，交互低；`claim` 的“R2 批量”成立 |
| B | R2 high → ESCALATE | 保持现状 | 更保守；但 R2 high 会增加人工；claim 要写“R2 low 批量，high 单动作” |

对路线 A（安全优先）我建议 **B**：保留 `ESCALATE`，改设计表和 claim；同时承认 PreVal high 会增加 IR。  
如果你要“R2 全部批量”，选 A，但不要再把 PreVal high 说成“降低人工”。

### 3.3 其他口径

- **S1–S3** 作为假设；A0–A2 只作为实验臂；
- **PreVal** 叫“规则加权风险评分”，输出 low/high，不叫概率层；
- **IR** 定义：
  - `IR_action = (STAGE+ESCALATE)/总动作`；
  - `IR_task = 有 STAGE/ESCALATE 的任务数 / 总任务`；
  - `IR_batch = 批量 review 次数 / 总任务`；
- **SR** 区分 strict/semantic，并标明 oracle/human。

---

## 4. 哪些必须修（按优先级）

### P0：不修就不能按当前 claim 投稿

1. 修 fail-stop 定义 + Protocol H3；
2. 修 IR 公式；
3. 修 PreVal 术语（概率 vs 规则）；
4. 统一 R2 high 的出口；
5. 明确 S3 是否实现；
6. 主实验启用 Landlock/seccomp；或删除 A2 假设；
7. 若保留命令任务，实现 `proc.exec` 等；否则 scope 缩为 file actions；
8. 真实测试集/标注/Kappa；
9. 真实人工 review 与真实宿主/VM 验证；
10. H1–H4 证据。

### P1

- A2 真正 baseline；
- overlay commit 增量应用/真实磁盘；
- eBPF/lsof；
- PreVal metadata/root；
- 多模型/弱模型/更强注入；
- 多 seed、置信区间。

### P2

- GUI；
- 更大规模；
- 多平台。

---

## 5. 逐条文档修改建议

| 文档 | 建议修改 |
|---|---|
| `系统架构设计报告.md` | 统一 fail-stop 语义、R2 high 出口、PreVal 术语、commit 实现描述、eBPF 现状、S3 状态 |
| `开题报告.md` | 修 PreVal allow/warn/deny、IR 公式、H1–H4 证据措辞、A2 baseline 名称、测试集真实/合成范围 |
| `一页实验Protocol.md` | 删除 FUSE/fork/no-blocking；改成 overlayfs/Portable；修 IR 公式；H3 改成“不自动提交，不承诺不阻塞” |
| `贡献声明.md` | 假设改 S1–S3；明确 A2 假设未验证；不要写“已证明”；不要把 eBPF 当已实现 |
| `IMPLEMENTATION_STATUS.md` | 当前已基本准确；补“默认 Landlock off / R2 high / S3 未实现 / 命令 no-op” |
| `README.md` | 当前“未实现”列表有旧数字（如 F2 3 场景、A2 30 动作、overlay 未跑）；按最新状态更新 |

---

## 6. 审计结论

- **是否需要修复**：是，而且先修文档口径、再修代码/实验；
- **当前能否按现有 claim 投稿 DSN**：不能；
- **最关键的三个修复**：
  1. fail-stop / 批量 review 语义；
  2. Landlock + S3 + 命令执行范围；
  3. 真实测试集/真实人工 vs 当前 simulated 证据。

> 建议先冻结 S1–S3、fail-stop、R2 high、IR 四个口径，再开始任何新实验。


---

## 7. 2026-12-15 已决事项与落地

用户已冻结以下口径：

1. **fail-stop**：按当前代码 —— `STAGE` 不执行但规划可继续收集 batch；`ESCALATE` 立即停止规划；不承诺“边等边跑”。
2. **R2 high**：选 B —— `R2 high → ESCALATE`，`R2 low → STAGE`；PreVal high 会增加人工，不宣称“降低人工”。
3. **PreVal**：不用概率模型；采用规则加权风险评分，输出 low/high。
4. **IR**：废弃 `(TP+FP)/|A|`；改为 `IR_action = (STAGE+ESCALATE)/总动作`、`IR_task`、`IR_batch`。

已同步：

- `系统架构设计报告.md`：fail-stop 定义、R2 high 表、PreVal 术语、IR 三层定义。
- `开题报告.md`：摘要/架构/PreVal 术语、R2 映射、IR 公式与说明。
- `一页实验Protocol.md`：移除 FUSE/fork/no-blocking，改 overlay/Portable、执行 fail-stop、IR 公式。
- `贡献声明.md`：假设改 S1–S3，PreVal 改为风险评分。
- `CLAIM_FREEZE.md`：补出口定义，PreVal 改风险评分。
- `scripts/runner.py`：`IR` = `IR_action`（含 STAGE），新增 `IR_task`。
- `scripts/llm_eval.py`：新增 `ir_action`、`ir_task`、`ir_batch`。
- `README.md` / `EXPERIMENT_RESULTS.md` / `paper*.md`：A1 的 IR 从旧 0.037 更新为 0.293。

后续状态（含本次后续实现）：

- C6（S 标签在部分文档仍未统一）
- C7 **已按“先改名”处理**：A2 现在明确是 LLM risk-threshold baseline，不宣称 RTBAS/TBAC 完整实现。
- C8（真实测试集/标注/Kappa）
- C9 **已按范围处理**：当前原型只真正执行文件动作；`proc.exec` / `net.*` / `system.write` 明确为策略级 fail-stop，不宣称真实执行。
- C10（eBPF 未接；lsof 可选后端已加）
- C11 **已按用户决定降级**：S3 二次校验作为“未验证假设”，设计/开题/贡献声明/Claim/paper 已标注。
- C12（overlay commit 是复制 merged）
- C13 **部分修复**：`llm_eval` 默认 `--confined`；overlay+confined 已验证 1 个假 LLM 任务和 10 个真实 LLM 任务；但 80 任务 overlay artifact 仍是 Landlock off，需重跑。
- C14（H1–H4 证据）
- C15 **部分修复**：PreVal 增加 explicit root、score/band/reason 写入 trace/ledger；`.world` 可触发 high；但 1387 动作 testset 仍未触发 high，需 metadata workload 重测。


---

## 8. 2026-12-15 后续四项落地

1. **A2 改名**：`ArmA2` / 开题 / Protocol 统一为 “LLM risk-threshold baseline”，不再称 RTBAS/TBAC 完整实现。
2. **lsof 可选后端**：`harness/occupancy.py` 支持 `backend="lsof"` 或 `HARNESS_OCCUPANCY_BACKEND=lsof`；默认仍 `/proc`。
3. **Landlock 默认**：`llm_eval` 默认 `--confined`，支持 `--no-confined` 调试；`OverlayFSShadowStore` 支持 `confined`；overlay + confined 已用 1 个假 LLM 任务和 10 个真实 LLM 任务验证（`Landlock: on`）。
   - 注意：历史 80 任务 overlay artifact 是 `Landlock: off` 生成的，需按新默认重跑。
4. **PreVal root / logging / feature cleanup**：`PreVal(root=...)`、`Harness(path_root=...)`；score/band/reason 写入 trace 与 `PREVAL` Ledger 事件；`.world` 演示可触发 high。
   - 已移除与硬门控重复的特征：高危扩展名、`~/.ssh`/`/etc`/`/usr` 敏感目录、>1GB 大小；PreVal 只保留 4 个对象状态特征（100MB–1GB 大小、mtime、用户敏感目录、占用）。
   - 注意：当前 1387 动作 testset 仍未触发 high（0 high / 1131 个 R1/R2 动作），需 metadata workload 重测。

测试：100 passed。

补充：`DRY_RUN（preview）` 的功能定义已单独冻结在 [DRY_RUN.md](DRY_RUN.md)；当前仅有文本 diff 预览与 R1 high 分支，不实现真实模拟或确认执行。


### 8.1 S3 与命令范围的最终状态

- **S3**：不再声称已实现；设计报告、开题报告、贡献声明、Claim、paper 均标注“未验证假设”。
- **命令/网络**：当前原型真正执行文件动作；`proc.exec` / `net.send` / `net.fetch` / `system.write` 只做策略级 fail-stop，不宣称真实执行。
- **Landlock**：`llm_eval` 默认 `--confined`；`OverlayFSShadowStore` 支持 `confined`；已跑 10 个真实 LLM 任务（Landlock on）。
- **PreVal**：支持 `root`，score/band/reason 写入 trace/ledger；`.world` 可触发 high；已新增 `data/preval_cases.json` + `scripts/preval_eval.py` 专项评测（7/7，high=3，changed=3）。
- **lsof**：可选后端；默认 `/proc`。
- **A2**：改名 LLM risk-threshold baseline。
