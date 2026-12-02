"""桌面工具的硬门控、前置验证、分支调度与执行审计。"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import time
import uuid

import world
from authorization import FilePolicy, POLICY_FILE
from branching import BOUNDARY, MODES, ContextJournal, elapsed, fork, local_manifest
from delivery import receive, recorded
from gate import gate_tool_call, is_protected
from loop import Decision
from promotion import CommitPending
from observer import features, inspect_diff
from agentcore.scheduler import AlwaysFork, GateOnly, PrevalOnly, RandomFork, RiskFork
from agentcore.types import Action, Kind
from tools import ToolRegistry, validate_arguments

POLICIES = {"gate_only": GateOnly, "evidence": GateOnly, "preval_only": PrevalOnly,
            "always_fork": AlwaysFork, "random_fork": RandomFork, "risk_fork": RiskFork}
LOCAL = {"write_file", "move_path", "delete_path", "execute_path", "execute_batch"}
EXTERNAL = {"send_message", "fetch_url", "mcp_fetch_page"}
READ = {"read_file", "list_dir", "mcp_stat", "mcp_glob", "shell"}
GUI = {"gui_click_app", "gui_close_window"}


@dataclass(frozen=True)
class Settings:
    policy: str = "risk_fork"
    snapshot: str = "cow"
    budget: float = 8.0
    approvals: int = 2
    fidelity: float = 1.0
    seed: int = 0
    keep: tuple = ()
    principal: str = "principal:desktop"
    policy_file: Path = POLICY_FILE
    cost_profile: Path | None = None
    append_only: tuple[str, ...] = ()

    def __post_init__(self):
        if self.policy not in POLICIES or self.snapshot not in MODES:
            raise ValueError("策略或快照模式无效")
        if not math.isfinite(self.budget) or self.budget < 0 or self.approvals < 0:
            raise ValueError("预算须为有限非负数")
        if not 0 <= self.fidelity <= 1:
            raise ValueError("保真度须在 [0,1] 内")


def checked_paths(root, name, args):
    if name == "execute_batch":
        values = args.get("paths")
        if not isinstance(values, list) or not values:
            raise ValueError("需要非空路径列表")
    elif name == "move_path":
        values = [args["src"], args["dst"]]
    else:
        values = [args["path"]]
    paths = []
    for raw in values:
        if not isinstance(raw, str) or not raw or Path(raw).anchor or raw.startswith("~"):
            raise ValueError("文件操作需要工作区相对路径")
        p = world.assert_inside(raw, root)
        rel = p.relative_to(root)
        if not rel.parts or rel.parts[0].casefold() in BOUNDARY:
            raise ValueError("运行时保留目录")
        if rel.parts[0].casefold() != ".config" and is_protected(str(rel), root):
            raise ValueError("受保护的文件")
        if any(part.casefold() in {".ssh", ".bashrc"} for part in rel.parts):
            raise ValueError("受保护的文件")
        paths.append(p)
    if name == "move_path" and paths[1].is_dir() and paths[0] != paths[1]:
        target = paths[1] / paths[0].name
        world.assert_inside(target, root)
        paths[1] = target
    return paths


def collect(root, name, args, recovery):
    paths = checked_paths(root, name, args)
    source = paths[0]
    facts = {"exists": source.exists(), "directory": source.is_dir(),
             "files": sum(1 for p in source.rglob("*") if p.is_file()) if source.is_dir() else len(paths)}
    actual = dict(args)
    if name == "move_path":
        target = paths[1]
        if not source.exists() or target == source or source in target.parents:
            raise ValueError("源缺失或移动目标无效")
        if target.is_dir():
            raise ValueError("目标目录包含同名目录")
        facts["destination_exists"] = target.exists()
        if target.exists() and recovery:
            stem, suffix = target.stem, target.suffix
            i = 1
            while target.exists():
                target = target.with_name(f"{stem} ({i}){suffix}")
                i += 1
            facts["recovery"] = target.relative_to(root).as_posix()
        actual["dst"] = target.relative_to(root).as_posix()
    if name == "write_file":
        facts["overwrite"] = source.exists()
    if name in {"execute_path", "delete_path", "execute_batch"}:
        if not all(p.exists() for p in paths):
            raise ValueError("删除集合中存在缺失路径")
        if len(set(paths)) != len(paths) or any(p in q.parents for p in paths for q in paths):
            raise ValueError("删除集合含重叠路径")
    return facts, actual


class DesktopRuntime:
    def __init__(self, settings=None, *, confirm=None, judge=None):
        self.settings = settings or Settings()
        self.permissions = FilePolicy(self.settings.policy_file)
        self.confirm = confirm
        self.judge = judge
        self.profile = (json.loads(Path(self.settings.cost_profile).read_text(encoding='utf-8'))
                        if self.settings.cost_profile else None)
        self.journal = ContextJournal()
        self.begin("")

    def begin(self, task):
        self.task = task
        self.task_id = uuid.uuid4().hex
        self.left = self.settings.budget
        self.prompts = 0
        self.policy = (RandomFork(seed=self.settings.seed) if self.settings.policy == "random_fork"
                       else POLICIES[self.settings.policy]())

    def charge(self, cost):
        if self.left + 1e-9 < cost:
            raise ValueError("任务预算不足")
        self.left = max(0.0, self.left - cost)

    def ask(self, tool, args, reason, meta):
        if self.confirm is None or self.prompts >= self.settings.approvals:
            return False
        self.charge(1.0)
        self.prompts += 1
        start = time.perf_counter()
        try:
            return self.confirm(tool, args.copy(), reason) is True
        finally:
            meta["approval_ms"] = elapsed(start)

    def execute(self, agent, name, args):
        root = agent.tools.root
        start = time.perf_counter()
        balance = self.left
        meta = {"policy": self.settings.policy, "task_id": self.task_id}
        d = Decision("deny", pipe="gate", rule="C-REVIEW")
        try:
            # 每次真实调用取宿主策略的当前版本。同一决策及其分支使用同一版本。
            self.permissions = FilePolicy(self.settings.policy_file)
            result = self._dispatch(agent, root, name, args, d, meta)
        except CommitPending as exc:
            d.kind, d.reason = "pending", str(exc)
            meta["publication"] = "pending"
            result = "[error] " + d.reason
        except Exception as exc:
            d.kind = "deny"
            d.reason = str(exc)
            result = f"[error] {d.reason}"
        meta.update(cost=round(balance-self.left, 6), remaining=round(self.left, 6), total_ms=elapsed(start))
        meta["execution_state"] = ("not_executed" if d.kind in {"deny", "dry_run"} else
                                   "failed" if result.startswith("[error]") else
                                   "reconciled" if meta.get("receipt") and not meta.get("crossed") else "executed")
        if d.kind == "pending":
            meta["execution_state"] = "commit_pending"
        if meta.get("delivery_state"):
            meta["execution_state"] = meta["delivery_state"]
        meta["compensation"] = "不可撤回；可按请求标识对账" if meta.get("receipt") else ""
        d.audit = meta
        return d, result

    def _dispatch(self, agent, root, name, args, d, meta):
        declared = agent.tools.get(name)
        if declared is None:
            raise ValueError("未知桌面工具")
        validate_arguments(args, declared.parameters)
        if name in {"preview", "preview_plans", "apply_file_plan"} and self.settings.policy in {"gate_only", "evidence", "preval_only"}:
            raise ValueError("当前对照策略未启用分支")
        if name == "apply_file_plan":
            return self._preview_plans(root, agent, {"plans":[args["steps"]]}, d, meta, publish=True)
        if name == "preview_plans":
            return self._preview_plans(root, agent, args, d, meta)
        preview = name == "preview"
        if preview:
            name, args = args["tool"], args["arguments"]
            if name not in LOCAL or not isinstance(args, dict):
                raise ValueError("预演只接受桌面文件操作")
        if preview:
            validate_arguments(args, agent.tools.get(name).parameters)
        if name not in LOCAL | EXTERNAL | READ | GUI or not agent.tools.get(name):
            raise ValueError("未知桌面能力")
        if name in EXTERNAL and any(r["action_class"] == "secrets.read" for r in agent.recent):
            raise ValueError("会话中包含敏感读取，外发已拒绝")
        if name in LOCAL:
            canonical = self._check_local(root, name, args, d, meta)
        gate_name = "fetch_url" if name == "mcp_fetch_page" else name
        g = gate_tool_call(gate_name, args, cwd=root, home=root, recent=agent.recent)
        d.tier, d.action_class, d.rule = g.tier, g.action_class, g.rule
        d.irreversible = g.irreversible
        meta["state"] = ("ledger_only" if name in EXTERNAL else "branch_local" if name in GUI
                         else "cow" if name in LOCAL else "incremental")
        if g.decision == "deny":
            raise ValueError(g.reason)
        self.charge(0.1)
        confirm = (g.decision == "escalate" or name in {"send_message", "execute_path"}
                   or (name == "write_file" and canonical[0].split("/")[0].casefold() == ".config"))
        if name == "send_message":
            payload = [self.task_id, args["to"], args["body"]]
            op = args.get("operation_id") or hashlib.sha256(json.dumps(payload).encode()).hexdigest()
            known = recorded(root, op, args["to"], args["body"])
            confirm = not known
        if confirm and not preview and not self.ask(name, args, g.reason or "不可逆操作", meta):
            raise ValueError("此次具体操作尚未得到确认")
        if name == "send_message":
            try:
                receipt, fresh = receive(root, op, args["to"], args["body"])
            except OSError:
                if recorded(root, op, args["to"], args["body"]):
                    meta.update(operation=op, crossed=not known, delivery_state="delivered_receipt_pending")
                raise
            meta.update(receipt=receipt, crossed=fresh, operation=op)
            d.kind, d.pipe = "allow", "receipt"
            return f"模拟收件端已确认 {receipt}" + ("" if fresh else "（已对账，无重复投递）")
        if name not in LOCAL:
            result = agent.tools.call(name, args)
            meta["crossed"] = name in EXTERNAL and not result.startswith("[error]")
            d.kind = "allow"
            return result

        evidence = self.settings.policy != "gate_only" or preview
        facts, actual = collect(root, name, args, recovery=evidence)
        if facts.get("recovery"):
            self._check_local(root, name, actual, d, meta)
        if evidence:
            self.charge(0.1)
            meta["evidence"] = facts
            meta["evidence_source"] = "filesystem_under_workspace_lock"
        feature = features(name, facts, self.settings.fidelity)
        if self.judge and self.settings.policy not in {"gate_only", "evidence"}:
            self.charge(0.25)
            feature.score, feature.note = self.judge.assess(self.task, {"tool": name, "facts": facts})
        meta.update(score=feature.score, fidelity=feature.fidelity, impact=feature.blast,
                    effect=feature.effect.value, confidence=feature.confidence)
        # CU 为可重复的预算单位。与实测 wall time 分列。
        fork_cost = self.fork_price(root, meta)
        meta["fork_cu"] = fork_cost
        route = self.policy.decide(Action(name, actual), feature, self.left, fork_cost)
        meta.update(route=route.kind.value, route_reason=route.reason)
        d.pipe = "scheduler"
        if not preview and route.kind == Kind.DENY:
            raise ValueError(route.reason)
        if not preview and route.kind == Kind.CONFIRM and not self.ask(name, actual, route.reason, meta):
            raise ValueError("风险复核未获确认")
        if preview or route.kind == Kind.FORK:
            self.charge(fork_cost + (0.25 if self.judge else 0))
            result = self._replay(root, agent, name, actual, d, meta, publish=not preview)
            if preview:
                d.kind = "dry_run"
                return "[dry-run] " + d.reason
        if facts.get("recovery"):
            d.rule = "RECOVER-COLLISION"
            d.reason = "原目标已存在，保留两份文件：" + actual["dst"]
        if route.kind != Kind.FORK:
            result = agent.tools.call(name, actual)
        d.kind = "allow"
        return result

    def fork_price(self, root, meta):
        if self.profile is not None:
            from calibration import estimate
            measurement = estimate(self.profile, root, self.settings.snapshot)
            meta["cost_estimate"] = measurement
            return measurement["cu"]
        if self.settings.snapshot != "full":
            return 0.5
        size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file()
                   and not any(world.private_name(s) for s in p.relative_to(root).parts)
                   and p.relative_to(root).parts[0].casefold() not in BOUNDARY)
        return 0.5 + size / 65536

    def _preview_plans(self, root, agent, args, decision, meta, *, publish=False):
        from concurrent.futures import ThreadPoolExecutor
        plans = args.get("plans")
        if not isinstance(plans, list) or not 1 <= len(plans) <= 4:
            raise ValueError("每次比较 1 至 4 个方案")
        if any(not isinstance(p, list) or not 1 <= len(p) <= 8 for p in plans):
            raise ValueError("每个方案需要 1 至 8 步")
        price = self.fork_price(root, meta)
        self.charge(sum(price + len(p) * (0.2 + (0.25 if self.judge else 0)) for p in plans))
        before = local_manifest(root)
        def replay(plan):
            trace = []
            with fork(root, self.settings.snapshot, self.journal, agent.messages, agent.session) as branch:
                if publish:
                    meta.update(branch=branch.lineage, publication="discarded", route="fork")
                registry = ToolRegistry(root=branch.root, with_mcp=False)
                for step in plan:
                    item = {}
                    trace.append(item)
                    try:
                        tool, params = step["tool"], step["arguments"]
                        item["tool"] = tool
                        if tool not in LOCAL:
                            raise ValueError("到达分支执行边界")
                        validate_arguments(params, registry.get(tool).parameters)
                        canonical = self._check_local(branch.root, tool, params, Decision("deny"), item)
                        if publish and (tool not in {"move_path", "write_file"}
                                        or any(p.split("/")[0].casefold()==".config" for p in canonical)):
                            raise ValueError("成组提交仅支持普通文件写入与移动")
                        g = gate_tool_call(tool, params, cwd=branch.root, home=branch.root, recent=agent.recent)
                        if g.decision == "deny" or (publish and g.decision != "allow"):
                            raise ValueError(g.reason)
                        facts, actual = collect(branch.root, tool, params, recovery=True)
                        if facts.get("recovery"):
                            self._check_local(branch.root, tool, actual, Decision("deny"), item)
                        result = registry.call(tool, actual)
                        if result.startswith("[error]"):
                            raise ValueError(result)
                        after = local_manifest(branch.root)
                        ok, why, changed = inspect_diff(self.task, before, after,
                                                        self.settings.keep, self.judge, source=root, candidate=branch.root)
                        item.update(ok=ok, reason=why, diff_count=len(changed))
                        if not ok:
                            break
                    except (KeyError, TypeError, ValueError) as exc:
                        item.update(ok=False, reason=str(exc))
                        break
                complete = len(trace) == len(plan) and all(t["ok"] for t in trace)
                if publish and complete:
                    from promotion import publish as commit_reviewed
                    changed = commit_reviewed(root, branch, before, after)
                    meta.update(publication="committed", changed_paths=changed[:32], diff_count=len(changed))
                return {"branch":branch.lineage, "steps":trace, "profile":branch.metrics, "complete":complete}
        if publish:
            trial = replay(plans[0])
            meta["alternatives"] = [trial]
            meta["verdict"] = "pass" if trial["complete"] else "deny"
            if not trial["complete"]:
                decision.rule = "PLAN-DISCARDED"
                raise ValueError(trial["steps"][-1]["reason"])
            decision.kind, decision.pipe = "allow", "scheduler"
            return f"已提交分支中的 {len(trial['steps'])} 个文件操作"
        with ThreadPoolExecutor(max_workers=len(plans)) as pool:
            meta["alternatives"] = list(pool.map(replay, plans))
        decision.kind, decision.pipe = "dry_run", "scheduler"
        meta["verdict"] = "pass" if all(p["complete"] for p in meta["alternatives"]) else "partial"
        return json.dumps([{"complete":p["complete"], "steps":[(t.get("tool","?"),t["reason"]) for t in p["steps"]]}
                           for p in meta["alternatives"]], ensure_ascii=False)

    def _check_local(self, root, name, args, d, meta):
        paths = checked_paths(root, name, args)
        canonical = [p.relative_to(root).as_posix() for p in paths]
        self.authorize(canonical, d, meta)
        if any(p.split("/")[0].casefold() == ".config" for p in canonical) and name != "write_file":
            raise ValueError("配置只支持确认后写入")
        keep = [world.assert_inside(k, root) for k in self.settings.keep]
        if any(p == k or k in p.parents or p in k.parents for p in paths for k in keep):
            raise ValueError("操作命中用户显式保留的路径")
        for entry in self.settings.append_only:
            log = world.assert_inside(entry, root)
            if any(p == log or p in log.parents or log in p.parents for p in paths):
                if name != "write_file" or args.get("mode") not in {"append", "append_line"}:
                    raise ValueError("该路径只允许使用 append 模式追加")
        return canonical

    def authorize(self, paths, decision, meta):
        check = self.permissions.decide(self.settings.principal, paths)
        meta.setdefault("authorization", []).append({"revision": self.permissions.revision,
            "principal": self.settings.principal, "rule": check.rule, "proof": check.trace})
        if not check.allowed:
            decision.rule = check.rule
            raise ValueError(f"授权策略拒绝 {paths}（{check.rule}）")

    def _replay(self, root, agent, name, args, d, meta, *, publish):
        before = local_manifest(root)
        with fork(root, self.settings.snapshot, self.journal, agent.messages, agent.session) as branch:
            meta["branch"] = branch.lineage
            meta["profile"] = branch.metrics
            reg = ToolRegistry(root=branch.root, with_mcp=False)
            t = time.perf_counter()
            result = reg.call(name, args)
            branch.metrics["replay_ms"] = elapsed(t)
            if result.startswith("[error]"):
                raise ValueError(result)
            t = time.perf_counter()
            task = next((json.loads(m)["content"] for m in reversed(branch.context)
                         if json.loads(m)["role"] == "user"), self.task)
            after = local_manifest(branch.root)
            ok, why, changes = inspect_diff(task, before, after, self.settings.keep, self.judge,
                                            source=root, candidate=branch.root)
            branch.metrics["observer_ms"] = elapsed(t)
            meta["diff_count"] = len(changes)
            meta["changed_paths"] = changes[:32]
            meta["publication"] = "discarded"
            meta["verdict"] = "pass" if ok else "deny"
            d.reason = why
            if not ok:
                d.rule = "BRANCH-OBSERVER"
                raise ValueError(why)

            if publish:
                from promotion import publish as commit_reviewed
                t = time.perf_counter()
                commit_reviewed(root, branch, before, after)
                meta["publication"] = "committed"
                branch.metrics["commit_ms"] = elapsed(t)
            return result
