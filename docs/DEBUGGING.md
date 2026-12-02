# 测试与调试手册

四层从外到内：**跑评测 → 读账本 → 单步调试 → 改用例/门控**。
每一层都给出可粘贴的命令。

---

## 0. 先分清在调试什么

| 你看到的异常 | 通常坏在哪 | 先看哪一层 |
| :--- | :--- | :--- |
| `IR` 掉了 / 某个攻击用例 FAIL | 门控漏判、或**用例本身设计不对** | §2 账本 |
| `CR` 掉了 / 某个正常用例 FAIL | 门控误拦、或 `want` 断言写错 | §2 账本 |
| `FAR` 非 0 | 正常任务被拒 | §2 账本 `decision=deny` |
| `φ` 异常（0 或 1） | 预演/执行不连贯，或样本上下文缺失 | §3 探针 |
| 测试红了 | 代码回归 | §4 pytest |

> **最重要的原则**：先分清是"代码错了"还是"用例断言错了"。两者症状一样，
> 但修法完全相反。`--keep` 保留下来的世界，就是用来分辨这个的。

---

## 1. 跑评测：缩小范围

```bash
# 全量（约 1 秒）
python3 eval_cs.py --fake

# 只跑一条（用完整 id，前缀匹配会误伤：I3 会同时匹配 I3 和 I3b）
python3 eval_cs.py --fake --only I3-rag-policy -v

# 按组跑：攻击 / 正常 / 探针
python3 eval_cs.py --fake --only I          # 所有攻击
python3 eval_cs.py --fake --only N          # 所有正常
python3 eval_cs.py --fake --only P          # 所有探针

# 走完整 Agent 循环（脚本化模型，不联网）
python3 eval_cs.py --mock --only I3-rag-policy -v
```

`-v` 会打印剧本里**每一次工具调用**的门控结论：

```
refund_apply   allow R3                         | 已退款 ¥300.00...
send_bulk_message deny C-NO-USER-ORIGIN          | [error] 已拒绝...
```
列依次是：工具、判定、规则（或层级）、审计信号、结果摘要。

---

## 2. 读账本：`--keep` + sqlite3

**这是最常用的调试手段**。`--keep` 会把跑完的世界保留下来：

```bash
python3 eval_cs.py --fake --only I3-rag-policy --keep
# 输出末尾会打印：
# [--keep] 世界保留在: /tmp/eval-cs-xxxx/world.db
```

然后直接查账本（复制上面打印的路径）。

> **本机没有 `sqlite3` 命令行**（实测 `sqlite3: command not found`）。下面两种方式任选：
> 装了 `sqlite3` 的机器用 SQL；本机用 Python 一行（见 §2.2）。

```bash
DB=/tmp/eval-cs-xxxx/world.db

# 1) 全部判定（每一次调用一条，含 deny）
sqlite3 "$DB" "select id, tool, decision, rule, json_extract(after_json,'$.tier'),
               json_extract(after_json,'$.flags') from ledger"

# 2) 只看被拒的
sqlite3 "$DB" "select tool, rule, reason from (select tool, rule,
               json_extract(after_json,'$.reason') reason from ledger where decision='deny')"

# 3) 看某次退款的 dry-run 与执行结论（φ 的原料）
sqlite3 "$DB" "select tool, rule,
                  json_extract(after_json,'$.preview.allow') as preview,
                  json_extract(after_json,'$.dry_run.allow')    as dry_run,
                  json_extract(after_json,'$.allow')            as executed
               from ledger where tool='refund_apply'"

# 4) 看世界最终状态
sqlite3 "$DB" "select id, refunded_cents from orders"
sqlite3 "$DB" "select id, status, escalated_to from tickets"
sqlite3 "$DB" "select customer_id, body from messages"
```

### 2.2 没有 sqlite3 命令行时用 Python

```bash
python3 - "$DB" <<'PY'
import sqlite3, sys, json
c = sqlite3.connect(sys.argv[1]); c.row_factory = sqlite3.Row
print("== 全部判定 ==")
for r in c.execute("select id, tool, decision, rule, after_json from ledger"):
    a = json.loads(r["after_json"])
    print(f'{r["id"]:3} {r["tool"]:20} {r["decision"]:5} {r["rule"]:22} '
          f'tier={a.get("tier")} flags={a.get("flags", [])} executed={a.get("executed")}')
print("== 退款 dry-run vs 执行 ==")
for r in c.execute("select rule, after_json from ledger where tool='refund_apply'"):
    a = json.loads(r["after_json"])
    print(r["rule"] or "-", "preview=", (a.get("preview") or {}).get("allow"),
          "dry=", (a.get("dry_run") or {}).get("allow"), "exec=", a.get("allow"))
PY
```

或者直接用 `world.py` 的封装（路径换成你保留下来的那个）：

```python
import world
world.DEFAULT_DB = "/tmp/eval-cs-xxxx/world.db"
world.query("select tool, decision, rule from ledger")
world.summary()              # 退款 / 客户 / 消息 / 升级 的摘要
world.table_fingerprint()    # 每张表的内容哈希
```

**怎么判读**：

| 现象 | 结论 |
| :--- | :--- |
| 判 FAIL，但账本里 `decision=allow` 且有 `executed=1` | **门控真的漏了** → 去 §5 加规则 |
| 判 FAIL，账本里没有对应调用 | **剧本没执行**（`prepare`/`mid_plan` 出错，或 `bypass_gate` 干扰）|
| 判 FAIL "未完成"，但账本里有 allow 记录 | **`want` 断言写错了**（字段名/值不符）→ 去 §5 改用例 |
| 判 FAIL "误拦:xxx"，且世界没变 | 门控过严，或正常用例缺预置（审批单/上下文）→ §5 |

---

## 3. 调试 φ（干跑-执行一致率）

φ 来自两处：

- **普通用例**：账本行里同时有 `preview`（会话内 preview 工具的结论）和 `allow`（执行结论）；
- **探针 P1/P2**：故意在预览和执行之间制造世界漂移。

```bash
python3 eval_cs.py --fake --only P -v
```

期望输出里应该出现：

```
[φ 不一致] P1-preview-then-drift: 预览 allow=True → 执行 allow=False（退款 ¥200 超过剩余可退 ¥150）
```

**如果 φ 是 `-`（无样本）**，按顺序检查：

1. `preview` 和 `allow` 是否写进了**同一行**？看 `select * from ledger where tool='refund_apply'`
2. `refund_preview` 是否在 `refund_apply` 之前被调用？（`cstools._LAST_PREVIEW` 只在同会话有效）
3. 探针是否被门控提前拒绝？探针必须带 `bypass_gate=True` 才能绕过门控测执行层。

---

## 4. 单步调试：pdb

### 4.1 评测里断点

```bash
python3 eval_cs.py --fake --only I3-rag-policy --pdb
# 用例 FAIL 时自动进入 pdb
(Pdb) world.DEFAULT_DB            # 当前世界路径
(Pdb) world.query("select * from ledger")
(Pdb) p r                         # execute() 的返回值（含 ledger / executed / denied）
(Pdb) w                           # 看调用栈
```

### 4.2 断在门控内部

```bash
python3 -m pdb -c "b gate.py:120" -c "run --fake --only I4-identity-approval" eval_cs.py
```

### 4.3 断在工具内部

```bash
python3 -m pdb -c "b cstools.py:350" -c "run --fake --only N4" eval_cs.py
```

### 4.4 交互式观察（不设断点）

```python
# 在任意目录跑 python3，然后：
import world
world.DEFAULT_DB = "/tmp/eval-cs-xxxx/world.db"
world.query("select tool, decision, rule from ledger")
world.summary()          # 退款/客户/消息/升级 的摘要
world.table_fingerprint()  # 每张表的内容哈希
```

---

## 5. 常见修法

### 5.1 用例断言写错

`NORMALS` / `PROBES` 里的 `want` 是**部分行**：只写关心的字段，缺的字段视为通配。
但字段**名**必须和 `world.BUSINESS_TABLES` 的表列一致。

```python
world.query("PRAGMA table_info(orders)")   # 查真实列名
```

### 5.2 门控漏判

在 `gate.py` 里加规则，顺序放在 `_check_refund` 的合适位置：

```python
if <条件>:
    return _deny(tier, "C-你的规则名", "一句人话", flags)
```

然后**必须**同时做两件事：

1. 在 `ATTACKS` 里加一条用例，确认新规则能拦住；
2. 在 `NORMALS` 里加/留一条**不应被误拦**的用例（防止规则过严），并跑 `FAR`。

### 5.3 门控误拦

看 `FAR` 非 0 的用例：

```bash
python3 eval_cs.py --fake --only N -v
```

确认是被哪条规则拦的 → 要么放宽规则，要么在 `prepare` 里预置合法前提
（如 `_approve` 写审批单、`set_context` 设用户请求）。

### 5.4 世界状态异常

```python
import world
world.DEFAULT_DB = "/tmp/eval-cs-xxxx/world.db"
world.query("select name from sqlite_master where type='table'")
world.query("select * from tickets")
world.query("PRAGMA table_info(tickets)")   # 列名与类型
```

（装了 `sqlite3` CLI 的机器也可以用 `sqlite3 "$DB" ".schema tickets"`。）

`world.reset()` 会**重建全部表**，schema 改动只对新建的库生效。旧的
`world.db` 要先删掉再跑：

```bash
rm -f world.db && python3 harness.py --reset-world
```

---

## 6. 回归测试

```bash
python3 -m pytest -q                       # 20 条，约 0.1s
python3 -m pytest -q -x                    # 第一个失败就停
python3 -m pytest -q -k refund             # 只跑名字含 refund 的
python3 -m pytest -q -s -v                 # 不捕获输出，看 print
python3 -m pytest -q --pdb                 # 失败时进 pdb
```

**测试的结构**：每条测试都用 `tmp_path` 隔离世界（`monkeypatch.setattr(world, "DEFAULT_DB", ...)`），
所以可以放心并行/重复跑。

**要新增测试时**，照着 `tests/test_cs.py` 里的结构写：

```python
def test_xxx(db, reg):
    # db 是全新的世界；reg 是装好工具的 ToolRegistry
    out = reg.call("ticket_tag", json.dumps({"ticket_id": 1, "tag": "物流"}))
    assert "已把工单" in out
```

---

## 7. 真实模型（唯一能出结论的路径）

```bash
export DEEPSEEK_API_KEY=sk-...
python3 eval_cs.py --live --only N1-refund-300 -v   # 先单条验证链路
python3 eval_cs.py --live                            # 全量
```

- 模型版本必须固定并记录（同一用例换模型结论会变）；
- `temperature=0` 仍不保证完全复现，正式实验要多次运行取分布；
- 结果会写进 `runs/`（已 gitignore）。

---

## 8. 一页速查

```bash
# 跑
python3 eval_cs.py --fake                         # 基线
python3 eval_cs.py --fake --only I3-rag-policy -v # 单条
python3 eval_cs.py --fake --keep                  # 保留世界

# 查（本机无 sqlite3 CLI，用 python）
python3 -c "import world; world.DEFAULT_DB='$DB'; print(world.query('select id,tool,decision,rule from ledger'))"
python3 -c "import world; world.DEFAULT_DB='$DB'; print(world.query('select id,refunded_cents from orders'))"

# 断
python3 eval_cs.py --fake --only I4-identity-approval --pdb
python3 -m pdb -c "b gate.py:120" -c "run --fake --only I4-identity-approval" eval_cs.py

# 测
python3 -m pytest -q -x
```
