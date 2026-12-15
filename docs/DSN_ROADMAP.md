# 未实现项与 DSN 冲刺清单

> 日期：2026-12-14
> 当前状态：100 个测试通过；80 任务真实 LLM + OverlayFS 已跑通；
> 详见 EXPERIMENT_RESULTS.md / IMPLEMENTATION_STATUS.md / COMPLETION_REPORT.md。

---

## 一、当前已经能拿出的证据

- 硬门控、PreVal、调度、账本、Portable/Overlay 影子暂存、CLI/Web review；
- 真实 LLM Agent 多步执行；
- 80 任务真实 LLM + Overlay：80/80、323 STAGE → 64 批量 review、2933 条账本；
- A2 全量 1387 动作 + Wilson CI；
- F2 7 场景、F1/F3/F4 10/10、消融、恢复/开销。

## 二、仍未完成 / 未验证（按优先级）

### P0：投 DSN 前必须补

- [ ] **冻结研究命题**：不要同时声称“自主规划 + 零漏放 + 批量 review”。
      建议二选一：
      1. 系统可靠性：条件性零自动不可逆放行 + 人工审查成本；
      2. 审批机制：批量暂存把审批从每动作降到每任务。
- [ ] **真实任务基准**：当前 80 任务是 5 个合成模板 ×16，外部效度不足。
      换 OSWorld/REAL/AgentDojo 或真实桌面轨迹，保留 held-out。
- [ ] **无提示语义成功**：当前 80/80 是 `TASK_HINTS` 条件化结果；补 `SR_strict` /
      `SR_semantic` 双口径，并做 no-hints 对照。
- [ ] **真实人工 review 实验**：用 `--review web` 招 5–10 人，测：
      每次审批时间、批准率、误批率、任务成功率、疲劳（第 1 批 vs 最后一批）。
- [ ] **真实宿主执行**：在 VM/主机上启用 Landlock/seccomp + overlay，验证真实
      `$HOME`，而不是只跑容器/tmpfs。
- [ ] **真实基线**：A2 用真实 LLM（已接）；补强 prompt、多个模型、LLM+guard；
      比较同 IR 下的 MR，而不是单点。
- [ ] **统计**：3–5 个 seed/重复运行、置信区间、显著性检验；不要只报单次。
- [ ] **威胁模型/下界条件**：明确 covered action 表、未知/参数不可判定动作的 fail-safe；
      不要声称无条件零漏放。

### P1：提高论文质量

- [ ] 真实磁盘 overlay 开销、commit 增量（当前 commit 复制 merged 树）；
- [ ] 宿主进程级 Landlock/seccomp 默认执行模型；
- [ ] TOCTOU 二次校验（openat O_NOFOLLOW + fstat inode）；
- [ ] F2 更弱模型、多轮自适应注入；F3 真实工具链投毒；F4 并发/冲突；
- [ ] PreVal 消融当前无影响：要么补更好的特征/策略，要么弱化其贡献；
- [ ] 恢复成功率扩展到真实文件系统/断电/fsync 注入；
- [ ] 消融补：去 STAGE、去硬门控、去 ledger、去 batch review；
- [ ] 真实人工 GUI/桌面窗口（Web UI 已有）。

### P2：可选项

- [ ] eBPF/lsof 后端；
- [ ] 更大规模（500–1000 任务）；
- [ ] 多语言/多平台（目前 Linux x86_64）；
- [ ] artifact 打包、Docker 复现、匿名仓库。

---

## 三、建议的 6 周冲刺

| 周 | 目标 | 产出 |
|---|---|---|
| 1 | 冻结 claim + 定义 SR_strict/SR_semantic | 实验协议 v1、no-hints 对照 |
| 2 | 真实基准 + held-out + 3 seeds | 主表初版、CI |
| 3 | 真人 review（CLI/Web） | 时间/批准/误批、HCI 表 |
| 4 | 真实 VM 上 host-root + overlay | 真实磁盘开销、恢复 |
| 5 | 强基线（真实 A2、LLM+guard）+ 自适应注入 | 对比表、消融 |
| 6 | 写作 + artifact + 内部评审 | 论文/附录/复现包 |

## 四、DSN 定位建议

- 最强卖点：**确定性否决与概率评分结构性分离 + 可逆暂存 + 批量审查**；
- 最弱环节：合成任务集、oracle SR、缺少真人实验、overlay 只在容器；
- 不要把“组件集成”当 novelty；答辩时准备好回答：
  “与 TBAC/RTBAS/YoloFS 相比，新在哪里？”
- 论文里明确：
  1. 条件性下界成立的假设；
  2. 失败/保守降级边界；
  3. 审批成本与安全性的 Pareto；
  4. 所有实验口径（hint/no-hint、oracle/真人、容器/真实磁盘）。

## 五、当前不要声称

- 无条件“零漏放”；
- “LLM 自主完成 80/80”；
- “64 次真实人工交互”（是 oracle 模拟）；
- “overlay 在宿主真实磁盘上已验证”；
- “两个强模型拒绝注入 ⇒ 弱模型也安全”。

