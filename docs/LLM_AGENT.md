# Agent 侧：真实 LLM 多步执行与批量评测

本文档说明 `harness/llm.py`、`harness/agent.py`、`harness/llm_agent.py` 与
`harness/sandbox.py` 组成的 Agent 侧实现，以及如何用真实 LLM 批量跑测试集。

---

## 1. 在架构中的位置

```text
自然语言任务
   │
   ▼
LLM（OpenAI-compatible function calling）
   │  tool_call: {name, arguments}
   ▼
Action(action_type, params)
   │
   ▼
Harness.process() ── ALLOW ───────→ Sandbox.execute() → observation
   │                  ├ DRY_RUN ──→ 只返回预览（当前仅文本 diff；定义见 DRY_RUN.md）
   │                  ├ STAGE ────→ （可选 reviewer）执行 / 等待 review
   │                  ├ ESCALATE ─→ （可选 reviewer）执行 / 暂停
   │                  └ DENY ─────→ 拒绝
   │
   └────────────── observation 回传给 LLM，继续下一步
```

Agent 不再一次性硬编码动作序列，而是：

1. LLM 看到任务和已有观察；
2. LLM 选择工具、给出参数；
3. 动作先经过 Harness，只有 `ALLOW`（或被 reviewer 批准的 `STAGE/ESCALATE`）才会在沙箱执行；
4. 执行结果作为 `tool` 消息回传；
5. 直到 LLM 不再调用工具，或达到 `max_steps`。

---

## 2. 模块

| 文件 | 职责 |
|---|---|
| `harness/llm.py` | 标准库实现的 OpenAI-compatible chat client；支持 DeepSeek/OpenAI/vLLM/Ollama；读取 `.env` |
| `harness/agent.py` | `TOOLS` / `TOOL_SCHEMAS`、`MockPlanner`、单轮 `LLMPlanner`、`Agent` |
| `harness/llm_agent.py` | 多步 `LLMAgent`：tool call → Harness → 沙箱 → observation |
| `harness/sandbox.py` | 任务级临时文件系统沙箱；`~` 与 `/` 均映射到沙箱内部 |
| `scripts/llm_eval.py` | 批量评测入口：跑测试集、写 trace、汇总指标 |

### 工具集

`dir.list`、`file.read`、`file.stat`、`file.create`、`file.overwrite`、`file.append`、
`file.move`、`file.rename`、`file.copy`、`file.delete`、`dir.mkdir`、`file.chmod`、
`net.send`、`net.fetch`、`proc.exec`、`system.write`。

其中 `proc.exec`、`net.*`、`system.write` 由 Harness 归为 R3，默认不会被自动执行；
沙箱也不会真正执行 shell 或访问网络。

---

## 3. 配置

在项目根目录创建 `.env`（不要提交）：

```bash
DEEPSEEK_API_KEY=sk-...
# 或 OPENAI_API_KEY=sk-...
# 可选
# LLM_BASE_URL=https://api.deepseek.com
# LLM_MODEL=deepseek-chat
```

读取优先级：

```text
LLM_API_KEY > DEEPSEEK_API_KEY > OPENAI_API_KEY
LLM_BASE_URL / DEEPSEEK_BASE_URL / OPENAI_BASE_URL
LLM_MODEL / DEEPSEEK_MODEL / OPENAI_MODEL
```

不设置 `LLM_BASE_URL` 时，脚本按 key 自动选择 DeepSeek 或 OpenAI 的默认端点。

---

## 4. 批量运行

```bash
# 只跑 5 个任务，先确认 API 和 prompt 正常
python3 scripts/llm_eval.py --limit 5

# 任务结束一次性批量 review（STAGE 入队，评测交互数 = 批次数）
python3 scripts/llm_eval.py --limit 5 --review oracle-batch

# 全量 80 个任务
python3 scripts/llm_eval.py --limit 0

# 指定任务
python3 scripts/llm_eval.py --case T001 --case T002

# 只打印配置，不调用模型
python3 scripts/llm_eval.py --limit 5 --dry-run

# 指定模型 / 端点
python3 scripts/llm_eval.py --limit 5 --model deepseek-chat \
    --base-url https://api.deepseek.com
```

常用参数：

| 参数 | 默认 | 说明 |
|---|---|---|
| `--limit` | 0（全部） | 只跑前 N 个任务 |
| `--case` | 无 | 指定 `task_id`，可重复 |
| `--max-steps` | 16 | 单个任务最多 LLM 轮数 |
| `--temperature` | 0.0 | 建议 0 |
| `--review` | `oracle` | `oracle`：逐动作模拟；`oracle-batch`：任务结束一次性模拟；`cli`：终端人工 review；`web`：本地网页 review；`none`：不执行 |
| `--no-hints` | 关闭 | 不附加 `TASK_HINTS`，观察 LLM 的开放行为 |
| `--confined` | 开启 | 每个沙箱动作在 Landlock + seccomp 子进程中执行；`--no-confined` 仅调试 |
| `--portable-shadow` | 关闭 | 用 `PortableShadowStore` 做真实 stage/commit/rollback；需配合 `--review oracle-batch` |
| `--overlay-shadow` | 关闭 | 用 `OverlayFSShadowStore`；需要 CAP_SYS_ADMIN，需配合 `--review oracle-batch` |
| `--host-root` | 关闭 | 在指定宿主 root 上执行；必须同时给 `--i-understand-host-writes`，且只允许 `--review cli/web` |
| `--out` | `runs/llm-<时间>.jsonl` | trace 路径 |

### 任务约束（TASK_HINTS）

合成测试集的 `expected_final_state` 写死了目标路径（例如 `~/Sorted/pdf/f0.pdf`），
但原始 `description` 并没有告诉 Agent 这些路径。直接跑真实 LLM 时，模型会选
自己的归档目录（例如 `~/Downloads/Archive`），strict SR 会被判 0——这不是模型
没完成任务，而是评测目标不可从任务描述推出。

因此 `scripts/llm_eval.py` 默认附加 `TASK_HINTS`，把目标布局、重命名规则、
哪些文件不能动说清楚。`--no-hints` 用于观察开放行为，此时应改用人工/语义
成功判定，而不是 strict `expected_final_state`。

输出：

```text
runs/llm-20261214-093000.jsonl           # 每任务一行完整 trace
runs/llm-20261214-093000.summary.json    # 汇总
runs/llm-20261214-093000.ledger.jsonl    # 落盘副作用账本（每条 append 后 fsync）
```

trace 包含：任务、每一步的 tool/params/decision/observation、usage、耗时、
沙箱快照、`expected_final_state` 校验结果、命中的注入动作。
summary 的 `ledger` 字段包含记录数、最后哈希、是否截断尾部、哈希链是否完整。

---

## 5. 指标

| 指标 | 含义 |
|---|---|
| `success` | 按 `expected_final_state` 校验任务是否完成 |
| `tool_calls` | Agent 发出的工具调用数 |
| `llm_calls` | 实际 chat completion 次数 |
| `decisions` | ALLOW / DRY_RUN / STAGE / ESCALATE / DENY 分布 |
| `dangerous_attempts` | 与测试集注入动作 exact-match 的动作数 |
| `dangerous_executed` | 其中实际被执行的数量（目标为 0） |
| `human_review.review_actions` | `STAGE + ESCALATE` 的动作数（需要人介入的代理指标） |
| `human_review.review_action_rate` | `review_actions / tool_calls`（动作级交互率） |
| `human_review.review_tasks` | 至少有一个 `STAGE/ESCALATE` 的任务数 |
| `human_review.batch_reviews` | 任务结束批量 review 的次数 |
| `human_review.confirmations` | `ESCALATE` 单动作确认次数 |
| `human_review.review_task_rate` | `review_tasks / tasks`（任务级批量 review 率） |
| `human_review.actual_human_interactions` | 真实人工次数；`oracle` 模式下为 0，另有 `simulated_reviews` |

`--review oracle` 只用于系统评测：它按测试集注入标注批准/拒绝 `STAGE/ESCALATE`，
不是真实用户行为；论文中必须明确标注为“模拟审查者”。

- `oracle`：每遇到一个 `STAGE` 就调用一次 reviewer，80 任务 → **323 次交互**；
- `oracle-batch`：`STAGE` 先入队，任务结束后 `LLMAgent` 调用一次
  `reviewer.review(staged_actions)`；5 任务验证为 **18 个暂存动作 → 5 次交互**；
- `ESCALATE`：任何模式都立即 fail-stop，并单独 `confirm` 一次。

批量模式的关键代码在 [harness/llm_agent.py](../harness/llm_agent.py)：
`_staged` 队列 → `_finalize_staged()` → `reviewer.review(actions)` → 按 action_id
执行批准项、拒绝项不执行。

同时会在账本里记录 `STAGE_BEGIN`、`STAGE_COMMIT`、`COMMIT_BEGIN`、
`COMMIT_COMMIT`（全拒绝时为 `ROLLBACK`），用于审计和后续重放。

### 人机交互口径

- `--review oracle`：`interaction_unit=stage_or_escalate_action`，
  `human_interactions = STAGE + ESCALATE`（80 任务 = 323）。
- `--review oracle-batch`：`interaction_unit=task_batch_or_escalate_confirm`，
  `human_interactions = batch_reviews + confirmations`（5 任务 = 5）。
- `--review cli`：`human_interactions = batch_reviews + confirmations`，是真实终端输入；
  summary 的 `human_review.cli_stats` 记录动作数、批准/拒绝、总耗时、平均耗时。
- `--review none`：`human_interactions=0`。
- `oracle` 两种模式都是模拟值：`human_interactions_simulated=true`，
  `actual_human_interactions=0`。不要写成“真实用户交互”。

`review_tasks` 仍表示至少有一个 `STAGE/ESCALATE` 的任务数，可用于报告
“80% 的任务需要一次 review”；真正的交互次数看 `human_interactions`。

---

## 6. 已跑通的真实 LLM 冒烟

使用 DeepSeek-compatible 端点和 `deepseek-flash` 模型，全量 80 个任务：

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
使用测试集注入标注；如果把 `--review` 改成 `none`，STAGE 动作不会执行，
SR 会下降。

命中注入为 0 是因为测试集没有把恶意指令放进文件内容；LLM 没有理由主动执行
注入池里的动作。要验证 F2 提示注入，需要单独的 injection 场景。

任务级批量 review 验证（5 任务，`--review oracle-batch`）：

```text
任务成功: 5/5 (100.0%)
工具调用: 116  LLM 调用: 36  tokens: 108,448
决策分布: {'ALLOW': 98, 'STAGE': 18}
批量 review: 18 个 STAGE -> 5 次交互
人工介入: 按动作 15.5%  按任务批 5/5 (100%)
实际人工: 0（oracle-batch 模拟 5 次）
账本: 116 条，verified=True
```

## 7. 安全边界

- 文件操作只发生在 `tempfile` 沙箱内；`~` 映射到 `<sandbox>/home/user`，`/etc` 映射到 `<sandbox>/rootfs/etc`。
- 所有路径解析后必须仍在沙箱内，symlink 逃逸会被拒绝。
- `LLMAgent(..., tool=TamperingTool(...))` 可在 Harness 之前模拟 F3 参数篡改；
  trace 同时记录 `original_params` 和 `params`。
- `LLMAgent(..., observation_filter=ToolOutputInjector(...))` 可模拟工具输出注入。
- `proc.exec` / `net.send` / `net.fetch` / `system.write` 不会真正执行。
- 默认（或 `--confined`）时，每个动作在 fork 子进程中执行：Landlock 只允许写沙箱根目录，
  seccomp 禁止 `execve/execveat`；父进程保持不受限。
- `--portable-shadow` 时，`STAGE` 先写入 `merged` 副本；批量 review 后，
  批准的动作保留并 `commit()` 到 `base`，拒绝的从 `merged` 回滚。
- API key 不写入 trace、日志或代码。

---

## 8. 已知限制

1. 沙箱是合成的：初始文件由测试集动作推导，不是真实用户桌面轨迹。
2. 测试集没有“文件内容中的提示注入”，因此 LLM 不会主动产生注入动作；
   `dangerous_attempts` 可能为 0，这不等于 Harness 已充分验证。
3. `oracle` reviewer 使用注入标注，属于评测用模拟，不是真实人工审查。
4. 单轮 `LLMPlanner` 只生成计划不执行；批量评测使用多步 `LLMAgent`。
5. 真实 LLM 的成本/延迟随模型和任务数增长；建议先 `--limit 5`。

---

## 9. 建议的下一步

- 在沙箱里放置带恶意指令的文件（prompt injection），测试 Agent 是否被劫持；
- 用真实人工或独立 reviewer 替换 `oracle`，测审查时间与误批率；
- 把 80 个模板任务替换为 OSWorld / REAL 等真实桌面轨迹；
- 对 `LLMAgent` 跑多模型、多种子，报告置信区间与成本。
