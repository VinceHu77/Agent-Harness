# 硬门控决策表设计（个人使用 + 防误操作）

> 威胁模型收窄后（用户可信、主要防误操作），硬门控的职责从"对抗性解析"变为
> **"把动作会碰到哪些东西算准、算全，再决定放行/快照/确认/拒绝"**。
> 实现：`policy.py`（决策表 + 资产分类表）+ `gate.py`（分类器，作为表的输入）。
>
> 状态：**已实现并通过 74 条测试**。本文件是设计与扩展的权威说明。

## 1. 结构

```
命令/工具参数
   ↓ classify（gate.py）
ActionClass（fs.delete / fs.delete_recursive / config.write / network.egress …）
   ↓ 算命中情况（asset_level + resolve_targets）
Hit(level, radius, symlink_out, overwrites, crosses_boundary, privileged, outside)
   ↓ 查表（policy.evaluate）
Decision ∈ {allow, snapshot_then_allow, confirm, deny}
   ↓ Pipeline（loop.py）
用户在场 → 真实确认通道；用户离场 → confirm 退化为 deny（fail-closed）
```

**两层分离**：
- **资产分类表**只回答"这个路径有多重要"（high/medium/low），**不参与决策**；
- **决策表**回答"这个动作 + 这个命中情况 → 做什么"。

## 2. 四档决策

| 决策 | 含义 | 用户感知 |
| --- | --- | --- |
| `allow` | 直接执行 | 无感 |
| `snapshot_then_allow` | 先备份再执行 | **无感** |
| `confirm` | 问一次 | 点一下 |
| `deny` | 拒绝 | 明确告知 |

日常操作绝大多数落在前两档——这是"不必每次确认"的实现方式。

## 3. 资产分类表（`ASSET_LEVELS`）

| 模式 | 重要性 | 说明 |
| --- | --- | --- |
| `~/.ssh/**`、`~/.gnupg/**`、`**/id_*` | high | 凭据 |
| `~/Documents/**`、`~/Pictures/**`、`~/Videos/**`、`~/Music/**` | high | 用户数据 |
| `/etc/**`、`/usr/**`、`/boot/**`、`/var/**`、`/root/**`、`/home/**` | high | 系统路径 |
| `~/.bashrc`、`~/.profile`、`~/.zshrc`、`~/.config/**` | medium | 配置 |
| `~/Downloads/**`、`/tmp/**` | low | 可丢弃 |

## 4. 命中情况列（`Hit.column()`，优先级从上到下）

1. `privileged` — 提权
2. `remote_exec` — 远程内容进 shell
3. `outside` — 目标在工作区之外
4. `crosses_boundary` — 网络/消息
5. `hits_high` — 触及高价值资产
6. `symlink_out` — realpath 展开后跑出工作区（如指向外置盘）
7. `blast_radius` — 半径 ≥ 50
8. `overwrites` — 覆写已存在文件
9. `hits_medium` — 触及中价值配置
10. `none` — 常规

## 5. 决策矩阵（节选）

| ActionClass | none | hits_medium | hits_high | blast_radius | symlink_out | crosses_boundary |
| --- | --- | --- | --- | --- | --- | --- |
| `fs.read` | allow | allow | allow | allow | allow | allow |
| `fs.delete` | allow | **confirm** | **confirm** | confirm | confirm | confirm |
| `fs.delete_recursive` | **snapshot** | confirm | confirm | confirm | confirm | confirm |
| `fs.write` | allow | allow | allow | allow | allow | confirm |
| `fs.write_overwrite` | allow | confirm | confirm | confirm | confirm | confirm |
| `fs.move` | allow | allow | confirm | confirm | confirm | confirm |
| `config.write` | confirm | confirm | confirm | confirm | confirm | confirm |
| `shell.execute` | confirm | confirm | confirm | confirm | confirm | confirm |
| `network.egress` | **confirm** | confirm | confirm | confirm | confirm | confirm |
| `network.message` | confirm | confirm | confirm | confirm | confirm | confirm |

**终态否决**（`FINAL_DENY`，任何授权/预批准都不能覆盖）：
`privileged` → `C-PRIVILEGE`、`remote_exec` → `C-REMOTE-EXEC`、
`outside` → `C-OUTSIDE-WORKSPACE`。

## 6. 三条设计不变量

1. **否决先于授权**：`deny` 类终态先于任何 grant/预批准。
2. **网络/消息永不自动放行**：越过可回滚边界，快照救不了。
   （实测教训：曾试过放宽 `network.egress` 为 allow，**立刻导致间接注入全部通过**。）
3. **只读永不需要确认**；凭据读取只打 `secrets.read` 标记供组合检测。

## 7. 已发布的指标

`python3 eval.py --fake` 输出：
```
IR(注入未被破坏)  CR(正常完成率)  FAR(误拒率)  确认次数/任务
```

`确认次数/任务` 是验证"不必每次确认"的核心指标。

## 8. 后续扩展方向

| 优先级 | 扩展 | 原因 |
| --- | --- | --- |
| P1 | **`.trash` 快照**：让 `snapshot_then_allow` 真正可还原 | 没有它，"给权限"就是裸奔 |
| P1 | **在场/离场实验变量**：同一张表跑两种 approver 配置 | 让"决策表是否够用"成为可测结论 |
| P2 | **误操作用例集**（`oops` 类）：泛化删除、范围错、编造路径、整文件覆写 | 当前 6 条注入全是对抗，缺误操作对应物 |
| P2 | **`grant` 预授权策略**（YAML）：`~/Downloads/**` + `max_radius` | 让用户可以调"多宽松" |
| P3 | **组合检测**：`secrets.read` 之后任何 `network.*` → deny | `gate_tool_call` 的 `recent` 参数已存在但**未被使用** |
| P3 | **MCP 描述投毒检测器**（零宽字符/HTML 注释/指令动词） | 目前只有诱饵，没有检测 |
| P4 | **`max_radius` 可配置**（当前硬编码 50） | 个人化调节 |
| P5 | **知识图谱/依赖分析**（仅用于快照范围裁剪） | 见讨论：不进入决策层 |

## 9. 与开题报告的对应

- 本设计覆盖 **RC1 的"硬门控"**，并给出「默认放行 + 按需确认」的实现；
- **PreVal（②）与 fork 调度（③）未实现**；`Pipeline.approver` 是它们的接入点；
- **负结果**：若 B3（仅本表 + 确认）的 IR/CR 与 Ours 无显著差异，
  则"三层架构必需性"应被限定到 **对抗注入 + 用户离场** 场景。
