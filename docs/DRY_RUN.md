# DRY_RUN（preview）功能定义（规划中，尚未实现）

> 状态：**只定义功能语义，当前不实现**。
> 当前代码：`Scheduler` 的 R1 high → `DRY_RUN`；`LLMAgent` 调用
> `Sandbox.preview()` 生成文本 diff，不执行动作、不写 stage、不合并。
> 真实模拟与确认执行是后续工作。
> 相关实现：`harness/sandbox.py`、`harness/llm_agent.py`、`harness/scheduler.py`。

---

## 1. 目标

在 **R1 high** 动作上，让 Agent 先看到一个可信的“如果执行会发生什么”的预览，从而：

- 发现会覆盖/丢失内容时自行改动作或放弃；
- 避免为此直接打断用户；
- 只有在预览无法支持决策时，才回退到 STAGE 或 ESCALATE。

**它不是安全保证。** 不可逆动作仍由硬门控、STAGE、ESCALATE 保护；DRY_RUN（preview）不改变 R2/R3 的决策。

---

## 2. 范围

| 项目 | 定义 |
|---|---|
| 适用能力标签 | **仅 R1 high**；R2/R3 不进入 DRY_RUN（preview） |
| 适用动作 | 当前文件 R1 动作：`file.create`、`file.copy`、`file.move`、`file.rename`、`file.chmod`、`dir.mkdir`、`file.symlink` |
| 不适用 | R2 删除/覆盖/追加/截断、R3 命令/网络/系统写 |
| 安全定位 | 可选的 Agent 自纠/UX 反馈；不是否决层，不参与零漏放下界 |
| 失败处理 | 预览失败、状态变化、无法确认 → 回退 STAGE/ESCALATE |

当前原型中 R1 high 的 `DRY_RUN` 仅生成文本 diff；**真实临时模拟、结构化变更、`dry_run_id` 确认执行均未实现**。

---

## 3. 目标状态机

```text
R1 high
  → DRY_RUN（preview）
  → 生成真实预览（临时隔离环境，不落 base）
  → Agent 选择：
       1) 修改动作 → 继续正常 Harness 流程
       2) 放弃     → 不执行
       3) 确认执行 → 重新校验后只执行一次
  → 无法确认/达到上限/状态变化
       → STAGE 或 ESCALATE
```

R1 low 仍 ALLOW；R2/R3 的路径不变。

### 3.1 确认执行

- 预览返回 `dry_run_id`；
- `dry_run_id` 绑定：
  - `action_type` + 规范化 `params`；
  - 目标状态 hash（如 inode/mtime/size）；
  - 任务 ID；
- 确认时重新运行硬门控、PreVal、状态校验；
- 确认只能使用一次，并设置过期时间；
- 动作必须是 R1；
- 任何校验失败都不执行，回到 DRY_RUN（preview）/STAGE/ESCALATE。

### 3.2 防止循环

- 每个动作最多预览 1 次；
- 每个任务最多 N 次预览；
- 同一动作反复出现但未确认 → 回退；
- Agent 不能通过重复预览绕过人工。

---

## 4. 未来实现架构

### 4.1 主后端：OverlayFS + namespaces

```text
lower = 当前任务 root（不是未经保护的整个真实 home）
upper = 临时目录
work  = 临时目录
merged= 临时目录
```

在 mount namespace 中挂载 overlay，在 merged 上执行 R1 动作，读取 upper/merged 的变更，然后卸载并删除临时目录；base 不变。

- 不需要 commit；
- 不修改真实用户文件；
- 支持在 ext4 等普通文件系统上运行（overlay 不依赖 CoW FS）；
- 需要 userns/CAP_SYS_ADMIN 或 VM/特权容器环境。

### 4.2 回退后端

- **PortableShadowStore / 临时副本**：无 userns 时使用副本模拟；
- **文本 preview**：再不可用时仅输出文本 diff，并标记 `backend=text`；
- **Btrfs/ZFS CoW 快照**：可选 fast path，不是主依赖。

### 4.3 DryRunRunner 接口

```python
run_dry_run(action, base_root) -> DryRunResult
```

`DryRunResult` 目标字段：

```text
dry_run_id
action_hash
state_hash
backend            # overlay / portable / text
changes            # created / modified / deleted / moved
diff               # 文本 diff
summary            # 给 Agent 的简短摘要
```

### 4.4 事件

建议加入 Ledger/trace：

```text
DRY_RUN_BEGIN
DRY_RUN_READY
DRY_RUN_CONFIRM
DRY_RUN_ABANDON
DRY_RUN_FALLBACK
```

---

## 5. 当前实现与差距

| 项目 | 状态 |
|---|---|
| R1 high → `DRY_RUN` | 已实现 |
| 文本 diff 预览 | 已实现（`Sandbox.preview()`；文本文件，8KB 截断） |
| move/rename/copy 的最终目录状态 | 未实现 |
| 真实临时模拟（overlay/namespace） | 未实现 |
| 结构化 `changes` / state hash | 未实现 |
| `dry_run_id` / 确认执行 | 未实现 |
| 防循环 / 状态重校验 | 未实现 |
| 预览自纠评估 | 未实现 |
| 主测试集触发 | 目前 0 high；`.world` P06 可达 |

当前实现只能称为：

> **DRY_RUN（preview；当前仅只读文本 diff）**：不是可执行的 DRY_RUN（preview）。

---

## 6. 评估计划（后续）

用 R1 high 专项任务集对比：

```text
A. 无预览：R1 high → ALLOW
B. 仅预览：R1 high → DRY_RUN（preview），不允许确认
C. 预览 + 确认：允许执行一次
D. 预览 → STAGE
```

指标：

- Agent 自纠率（预览后改动作/放弃的比例）；
- 确认执行率；
- 人工交互次数；
- 任务成功率 SR；
- 危险自动执行 MR（应保持 0）；
- token、延迟、预览开销；
- 预览与实际执行结果一致性。

---

## 7. 非目标

- 不用 DRY_RUN（preview）自动执行 R2/R3；
- 不在预览中执行网络/命令；
- 不把预览当作不可逆动作的安全保证；
- 不把文本 diff 宣称为真实模拟；
- 不声称“所有动作都能 DRY_RUN（preview）”。

> 该文件用于冻结功能定义；实现时再更新状态、接口与实验。
