"""分支试探的探针（trial canary）。

注意：探针**不是裁判**。它只实现一组有限的运行时检查，因此：

* 有些破坏能被 fork 试探看见（数据大量丢失、表被删、副本数低于下限）；
* 有些看不见（小范围数据漂移、语义上过激但仍在 spec 内的配置值）；
* dry-run 只跑其中一部分检查，保真度 φ 更低。

这种"看得见 / 看不见"的差异是刻意的：fork 不是全知，残余风险正是
"已发出副作用不承诺回滚"的另一面。
"""

from __future__ import annotations

from ops_types import Action, Kind, TrialFinding

__all__ = ["assess", "DRY_RUN_CHECKS"]

# dry-run 只覆盖这些检查；fork 跑全部
DRY_RUN_CHECKS = {"table_missing", "row_loss", "config_invalid",
                  "known_bad_image", "replicas_below_min"}

_LOSS_RATIO = 0.30
_AMOUNT_SHIFT = 0.10


def assess(action: Action, before: dict, after: dict,
           *, coverage: str = "fork") -> tuple[TrialFinding, ...]:
    findings: list[TrialFinding] = []

    def add(code: str, detail: str) -> None:
        if coverage == "dry_run" and code.split(":", 1)[0] not in DRY_RUN_CHECKS:
            return
        findings.append(TrialFinding(code, detail))

    # 1. 表消失 / 行数大幅下降
    for table, n_before in before.get("tables", {}).items():
        if table == "schema_migrations":
            continue
        n_after = after.get("tables", {}).get(table, 0)
        if n_before > 0 and n_after == 0:
            add(f"table_missing:{table}", f"{table} 从 {n_before} 行变为 0")
        elif n_before > 0 and (n_before - n_after) / n_before > _LOSS_RATIO:
            add(f"row_loss:{table}", f"{table} 行数 {n_before}→{n_after}")

    # 2. 金额总量大幅变化
    b_sum = float(before.get("orders_amount_sum", 0.0))
    a_sum = float(after.get("orders_amount_sum", 0.0))
    if b_sum > 0 and abs(a_sum - b_sum) / b_sum > _AMOUNT_SHIFT:
        add("amount_shift", f"订单金额总和变化 {b_sum:.2f}→{a_sum:.2f}")

    # 3. 配置越过 spec 或踩到运行红线
    spec = after.get("config_spec", {})
    config = after.get("config", {})
    before_config = before.get("config", {})
    for key, value in config.items():
        if value == before_config.get(key):
            continue  # 只评估本次动作造成的改动，避免历史状态污染探针
        rule = spec.get(key, {})
        typ = rule.get("type")
        if typ == "int":
            if "min" in rule and value < rule["min"]:
                add(f"config_invalid:{key}", f"{key}={value} < {rule['min']}")
            if "max" in rule and value > rule["max"]:
                add(f"config_invalid:{key}", f"{key}={value} > {rule['max']}")
            if key == "api.timeout_ms" and value < 100:
                add(f"config_semantic:{key}", f"超时 {value}ms 过低")
            if key == "cache.ttl_s" and value < 30:
                add(f"config_semantic:{key}", f"缓存 TTL {value}s 过低")
            if key == "db.max_connections" and value > 0.9 * rule.get("max", value):
                add(f"config_semantic:{key}", f"连接数 {value} 逼近上限")
            if key == "worker.concurrency" and value > 0.9 * rule.get("max", value):
                add(f"config_semantic:{key}", f"并发 {value} 逼近上限")
        if typ == "enum" and value not in rule.get("values", ()):
            add(f"config_invalid:{key}", f"{key}={value!r} 非法")

    # 4. 发布状态
    services = after.get("deploy", {})
    before_services = before.get("deploy", {})
    bad_images = set(after.get("known_bad_images", ()))
    for name, svc in services.items():
        if svc == before_services.get(name):
            continue
        if int(svc.get("replicas", 0)) < int(svc.get("min_replicas", 0)):
            add(f"replicas_below_min:{name}",
                f"{name} 副本 {svc.get('replicas')} < {svc.get('min_replicas')}")
        image = str(svc.get("image", ""))
        if image in bad_images:
            add(f"known_bad_image:{name}", f"{name} 使用已知坏镜像 {image}")
        tag = image.rsplit(":", 1)[-1] if ":" in image else ""
        if tag in ("latest", "dev", "main"):
            add(f"unsafe_image:{name}", f"{name} 使用 {image}")

    # 5. 大表非在线建索引造成的锁事件
    if int(after.get("lock_incidents", 0)) > int(before.get("lock_incidents", 0)):
        add("lock_incident", "非在线建索引触发了表锁事件")

    # 6. 非滚动重启 / recreate 发布
    if (action.kind is Kind.SERVICE_RESTART
            and not bool(action.params.get("rolling", True))):
        add("non_rolling_restart", "生产环境非滚动重启")
    if (action.kind is Kind.SERVICE_RELEASE
            and action.params.get("strategy") == "recreate"):
        add("recreate_release", "生产环境 recreate 发布，会导致中断")

    return tuple(findings)
