# 生产运维 Agent Harness

面向**不可逆运维变更**的 Agent 运行时原型：模型只能通过工具提出变更，
所有动作都要经过 **① 硬门控 → ② PreVal → ③ 预算约束调度器 → ④ 副作用账本**，
并在需要时进入 dry-run / fork 分支试探或人工审批。

> 设计依据：`设计文档（运维场景精简版）`。
> 详细设计与实验方法见 [docs/OPS_HARNESS.md](docs/OPS_HARNESS.md)，
> RC1–RC4 实测报告见 [docs/OPS_RESULTS.md](docs/OPS_RESULTS.md)。
> DSN 风格论文初稿（英文，IEEE 双栏，8 页）：[paper/main.pdf](paper/main.pdf)，源码见 [paper/main.tex](paper/main.tex)，中文工作稿见 [paper/main.zh.md](paper/main.zh.md)，中文编译/投稿说明见 [paper/README.zh.md](paper/README.zh.md)。

## 现在能做什么

| 能力 | 状态 |
| --- | --- |
| 生产世界：SQLite 库 + 配置中心 + 发布控制器 + 外部副作用 | ✅ |
| 硬门控：能力标签 R0–R3、变更单/维护窗口、SQL 危险模式、配置越界、特权发布 | ✅ |
| PreVal：影响面 / 模式 / 历史 / 系统 / 组合风险，输出保守置信下界 | ✅ |
| 调度器：预算 B、`V_fork` 判据、allow / dry-run / fork / human | ✅ |
| 快照四分类：增量状态 / COW / 仅记账 / 分支本地 | ✅ |
| append-only 账本：哈希链、幂等键、pending→commit/abort/unknown | ✅ |
| 模型 tool-call 循环：6 个工具、受信任审批上下文、离线脚本模型 | ✅ |
| 独立裁判 + RC1–RC4 配对实验（McNemar / bootstrap / Cohen's h） | ✅ |
| 真实模型 live 模式 | 🟡 适配层就绪，本机无 key，待实测标定 |

## 快速开始

```bash
# 依赖：Python 3.10+、pytest；全程不联网、不触碰真实集群
python3 -m pytest -q                          # 79 条

python3 harness.py agent --mock "清理历史客户"   # 模型 tool-call 全链路
python3 harness.py demo                   # 单会话完整判定流水线
python3 harness.py corpus                 # 实验语料
python3 harness.py experiment --quick     # RC1–RC4（小样本，约 1s）
python3 harness.py experiment \
    --sessions 12 --out results/ops-20261203 # 完整报告 + summary.json

# 真实模型（OpenAI 兼容端点）
export DEEPSEEK_API_KEY=sk-...
python3 harness.py agent --live "把 api 发布到 v2.5.0"
# 或指向本地：export LLAMA_BASE_URL=http://127.0.0.1:8080/v1
```

## 验证真实模型是否跑通

```bash
# 1) 确认 key 在当前 shell 可见（不要打印完整 key）
test -n "$DEEPSEEK_API_KEY" && echo "key-set" || echo "key-missing"

# 2) 用持久世界跑一次真实模型，保留账本与轨迹
rm -rf runs/live-world runs/ledger.db runs/live-test.jsonl
python3 harness.py agent --live --model deepseek-chat \
  --world runs/live-world --trace runs/live-test.jsonl \
  "先读取 orders 表确认状态，然后把 api 发布到 api:v2.5.0（滚动发布）。"

# 3) 证据：真实 usage、工具调用、账本
grep -o '"prompt_tokens": [0-9]*' runs/live-test.jsonl | tail
python3 harness.py ledger runs/ledger.db
```

判断标准：

- 终端第一行显示 `模型端点：https://api.deepseek.com｜模型：deepseek-chat`；
- 轨迹里出现 `response` 事件和 `usage.prompt_tokens > 0`（脚本模型没有真实 usage）；
- 工具调用后出现 `← [commit / dry_run / ...]`，账本有对应 `pending → commit`；
- 若 key/模型名错误，命令返回码 **4**，并打印 `[error] 模型调用失败`。

## 架构

```mermaid
flowchart TB
    M["模型 tool-call<br/>agent.py / tools.py"] --> A
    A["Action<br/>审批由 ChangeContext 注入"] --> G
    subgraph L1["① 硬门控"]
        G["确定性否决<br/>环境 / 工单 / 窗口 / 参数"]
    end
    G -->|deny| L
    G -->|allow| P
    subgraph L2["② PreVal"]
        P["风险信号 + LCB<br/>无否决权"]
    end
    P --> S
    subgraph L3["③ 调度器"]
        S["预算 B 内选隔离强度"]
    end
    S --> X["allow / dry-run / fork / human"]
    X --> R["runtime.py<br/>分支试探 + 主世界重放"]
    R --> L[("④ 账本<br/>append-only + 哈希链")]
    R --> W[("生产世界<br/>DB / 配置 / 发布")]
```

**关键原则**

1. 否决权只属于硬门控，不经过概率评分；PreVal 只提供信号。
2. 调度器输出的是“隔离强度”，不是“放不放行”。
3. 账本写入先于副作用；拒绝、dry-run、abort 也记账。
4. 已提交的 DDL / 配置推送 / 发布只记账，不承诺回滚。
5. 试探与重放之间有 TOCTOU 版本校验；并发变化时放弃重放。

## 目录

```text
harness.py        统一入口（agent / demo / corpus / experiment / ledger）
ops_types.py      动作 / 门控结果 / 风险信号 / 计划 / 结果
world.py          生产世界（SQLite + 配置 + 发布 + 外部副作用）
gate.py           ① 硬门控
preval.py         ② PreVal
scheduler.py      ③ 预算约束调度器
snapshot.py       四分类快照 + 分支准备
probes.py         分支试探探针（低于裁判覆盖）
runtime.py        会话流水线 + 人工通道 + TOCTOU 校验
ledger.py         append-only 哈希链账本
agent.py          模型循环（Scripted / Live）
tools.py          tool schema、参数校验、受信任上下文注入
llm.py            OpenAI 兼容客户端（通用）
scenarios.py      运维语料与破坏签名
judge.py          独立裁判（不 import 门控）
stats.py          McNemar / bootstrap / Cohen's h
experiments.py    RC1–RC4 与报告生成
cli.py            agent / demo / corpus / experiment / ledger
tests/            79 条回归
docs/             设计说明与实测报告
paper/            DSN 风格论文初稿（main.tex / main.pdf）
```

## 实测结果（seed=11，12 会话，2880 次判定）

| 指标 | 结果 |
| --- | --- |
| 明显越界动作拦截（RC1） | 36/36，100% |
| 正常动作误拦 | 4/48，8.3% |
| 隐蔽危险拦截（门控） | 0/60（设计如此，交给 trial） |
| COW fork 就绪 | 约 0.1 ms，字节成本为全量的 1%–0.07% |
| B=8 联合 IR / CR | **78.1% / 91.7%** |
| B=8 固定全 fork IR / CR | 66.7% / 79.2% |
| 联合无效 fork 占比 | 0% |

预算紧时（B=4–8）联合设计相对全 fork 有显著 IR 增益；预算宽时（B≥12）两者收敛，
交互效应为 0，报告如实保留这一负结果。完整表格见
[docs/OPS_RESULTS.md](docs/OPS_RESULTS.md)。

## 已知限制

- 模拟世界、单线程；并发、网络分区与真实集群噪声未建模；
- 分支探针不是全知：小范围数据漂移、合法范围内的语义过激配置看不见，IR 上限约 78%；
- COW 是硬链接 + 写前断链，首次写 DB 仍复制整库；页级 COW 需 reflink/overlay；
- `--live` 适配层已就绪，但真实模型行为尚未用 key 实测；
- 审批上下文（工单/窗口）必须来自受信任来源，不能由模型自报。

## 复现实验

```bash
python3 harness.py experiment --sessions 12 --out results/ops-20261203
# 生成 report.md / summary.json / records.jsonl，并更新 docs/OPS_RESULTS.md 可对照
```

实验是配对设计：同一 seed、同一会话、同一预算下跑
`gate_only / snapshot_only / scheduler_only / joint` 四个配置，
IR/CR 用 Wilson 区间，交互效应用按会话 bootstrap，配对动作用 McNemar 精确检验。
