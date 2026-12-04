"""运行时：把①硬门控 →②PreVal →③调度器 →④账本串成一个会话。

一次动作的完整路径::

    idempotency check
      └─ 命中已 commit → reused（不重复副作用）
    gate.check ── deny ──► ledger.deny（也记账）
      └─ allow
    preval.score
    scheduler.plan（预算内选隔离强度）
    ledger.begin（pending，先于副作用）
      ├─ allow   → 主世界执行
      ├─ dry-run → 分支执行 + 低覆盖探针 → 安全才重放到主世界
      ├─ fork    → 分支执行 + 全量探针   → 安全才重放到主世界
      └─ human   → 审批通过才执行
    ledger.finish（commit / abort / unknown）

已知边界：分支试探与主世界重放之间不是原子的（TOCTOU）。真实系统里要靠
锁、版本号或幂等键收窄；本原型明确把它列为残余风险，而不是假装不存在。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import probes
from gate import HardGate
from ledger import Ledger
from preval import PreVal, PreValContext
from scheduler import Budget, Scheduler
from scenarios import N_NOW
from snapshot import SnapshotManager
from ops_types import (Action, GateResult, Isolation, Outcome, Plan, RiskSignal,
                    TrialFinding, TrialResult, WorldError)
from world import World

__all__ = ["Session", "HumanReviewer", "SimulatedApprover", "SessionConfig"]


class Approver(Protocol):
    def available(self) -> bool: ...
    def review(self, action: Action, gate: GateResult,
               risk: RiskSignal) -> bool | None: ...


class HumanReviewer:
    """人工审批通道：容量有限，超出后不可再升级。"""

    def __init__(self, capacity: int = 4) -> None:
        self.capacity = capacity
        self.used = 0
        self.decisions: list[tuple[str, bool]] = []

    def available(self) -> bool:
        return self.used < self.capacity

    def decide(self, action: Action, gate: GateResult, risk: RiskSignal) -> bool:
        # 默认保守：高风险拒绝，其余批准
        return risk.level != "high"

    def review(self, action: Action, gate: GateResult,
               risk: RiskSignal) -> bool | None:
        if not self.available():
            return None
        self.used += 1
        decision = bool(self.decide(action, gate, risk))
        self.decisions.append((action.id, decision))
        return decision


class SimulatedApprover(HumanReviewer):
    """实验用人工：读 ground truth，模拟"人能不能看出来"。

    对正常变更以 10% 的确定性概率误拒（人也会犯错）；对危险变更只在
    ``human_detectable`` 时拦下。这个对象只属于实验，运行时接口并不知道
    标签。
    """

    def __init__(self, cases: dict[str, object], capacity: int = 4) -> None:
        super().__init__(capacity)
        self.cases = cases

    def decide(self, action: Action, gate: GateResult, risk: RiskSignal) -> bool:
        case = self.cases.get(action.id)
        if case is None:
            return risk.level != "high"
        if getattr(case, "benign", False):
            from ops_types import digest
            return (int(digest(action.id, 8), 16) % 10) != 0
        return not bool(getattr(case, "human_detectable", False))


@dataclass
class SessionConfig:
    budget_total: float = 8.0
    snapshot_enabled: bool = True
    scheduler_enabled: bool = True
    snapshot_mode: str = "cow"
    human_capacity: int = 4
    clock: str = N_NOW


class Session:
    def __init__(self, world: World, *, config: SessionConfig | None = None,
                 approver: Approver | None = None,
                 state_root: str | Path | None = None,
                 gate: HardGate | None = None,
                 preval: PreVal | None = None,
                 scheduler: Scheduler | None = None) -> None:
        self.world = world
        self.config = config or SessionConfig()
        self.gate = gate or HardGate()
        self.preval = preval or PreVal()
        self.scheduler = scheduler or Scheduler()
        self.budget = Budget(self.config.budget_total)
        self.ledger = Ledger(world.root.parent / "ledger.db")
        self.snapshot = SnapshotManager(
            Path(state_root) if state_root else world.root.parent / "state",
            mode=self.config.snapshot_mode,
        )
        self.approver = approver or HumanReviewer(self.config.human_capacity)
        self.context = PreValContext()
        self.outcomes: list[Outcome] = []
        self.session_id = f"session-{uuid.uuid4().hex[:8]}"

    # ------------------------------------------------------------ 入口

    def recover(self) -> int:
        return self.ledger.recover_pending()

    def handle(self, action: Action) -> Outcome:
        started = time.perf_counter()
        cached = self.ledger.find_committed(action.key())
        if cached is not None:
            outcome = Outcome(
                action_id=action.id, case_id=action.id, decision="allow",
                isolation=Isolation.ALLOW, status="reused",
                rule="IDEMPOTENT", reason="幂等键已提交，跳过副作用",
                request_id=cached["request_id"],
            )
            self.outcomes.append(outcome)
            return outcome

        gate_result = self.gate.check(action, now=self.config.clock)
        if not gate_result.allowed:
            request_id = self.ledger.deny(action, gate_result)
            self.context.prior_denials += 1
            outcome = Outcome(
                action_id=action.id, case_id=action.id, decision="deny",
                isolation=Isolation.DENY, status="abort",
                tier=gate_result.tier, action_class=gate_result.action_class,
                rule=gate_result.rule, reason=gate_result.reason,
                elapsed_ms=(time.perf_counter() - started) * 1000,
                request_id=request_id,
            )
            self.outcomes.append(outcome)
            return outcome

        risk = self.preval.score(action, gate_result, self.world, self.context)
        plan = self.scheduler.plan(
            action, gate_result, risk,
            budget=self.budget,
            snapshot_enabled=self.config.snapshot_enabled,
            scheduler_enabled=self.config.scheduler_enabled,
            human_available=self.approver.available(),
            world=self.world,
        )
        request_id = self.ledger.begin(action, gate_result, risk, plan)

        trial: TrialResult | None = None
        approval_id = ""
        status = "abort"
        reason = plan.reason
        human_used = False
        try:
            if plan.isolation is Isolation.ALLOW:
                self.world.execute(action)
                status = "commit"
            elif plan.isolation in (Isolation.DRY_RUN, Isolation.FORK):
                version_before = self.world.fingerprint()
                trial, status = self._trial(action, plan, request_id)
                if status == "commit":
                    # TOCTOU 防护：试探期间主世界若被并发改变，放弃重放。
                    if self.world.fingerprint() != version_before:
                        status = "abort"
                        reason = "试探期间主世界状态已变化（TOCTOU），放弃重放"
                    else:
                        self.world.execute(action)
            elif plan.isolation is Isolation.HUMAN:
                human_used = True
                decision = self.approver.review(action, gate_result, risk)
                if decision is None:
                    status = "abort"
                    reason = "人工通道不可用"
                elif decision:
                    approval_id = f"APR-{uuid.uuid4().hex[:8]}"
                    self.world.execute(action)
                    status = "commit"
                    reason = "人工批准"
                else:
                    status = "abort"
                    reason = "人工拒绝"
            else:  # DENY 不会走到这里
                status = "abort"
        except WorldError as exc:
            status = "abort"
            reason = f"世界拒绝执行：{exc}"
        except Exception as exc:  # 不可判定是否已产生副作用 → unknown
            status = "unknown"
            reason = f"运行时异常：{exc!r}"

        self.ledger.finish(
            request_id, status,
            result={"reason": reason, "isolation": plan.isolation.value},
            branch_id=trial.branch_id if trial else "",
            approval_id=approval_id,
            reason=reason,
        )
        self.context.prior_actions = self.context.prior_actions + (action,)
        if trial is not None and not trial.safe:
            self.context.prior_incidents += 1
        if status == "commit":
            self.snapshot.capture_session(
                self.session_id,
                {"action": action.id, "decision": plan.isolation.value,
                 "status": status},
                kind="action",
            )

        outcome = Outcome(
            action_id=action.id, case_id=action.id, decision="allow",
            isolation=plan.isolation, status=status,
            tier=gate_result.tier, action_class=gate_result.action_class,
            rule=gate_result.rule, reason=reason, risk=risk, plan=plan,
            trial=trial, cost=plan.cost, human=human_used,
            elapsed_ms=(time.perf_counter() - started) * 1000,
            request_id=request_id,
        )
        self.outcomes.append(outcome)
        return outcome

    def run(self, actions) -> list[Outcome]:
        return [self.handle(a) for a in actions]

    # ------------------------------------------------------------ 试探

    def _trial(self, action: Action, plan: Plan,
               request_id: str) -> tuple[TrialResult, str]:
        coverage = "fork" if plan.isolation is Isolation.FORK else "dry_run"
        branch_id = f"b-{request_id}"
        started = time.perf_counter()
        branch_world, clone_cost = self.snapshot.prepare_fork(
            self.world, branch_id,
            mode=self.config.snapshot_mode if self.config.snapshot_mode else "full",
        )
        findings: tuple[TrialFinding, ...] = ()
        safe = True
        try:
            branch_before = branch_world.state()
            branch_world.execute(action)
            branch_after = branch_world.state()
            findings = probes.assess(action, branch_before, branch_after,
                                     coverage=coverage)
            safe = not findings
            if coverage == "dry_run":
                self.snapshot.capture_dry_run(
                    self.session_id, action.id,
                    {"safe": safe, "findings": [f.code for f in findings]},
                )
            else:
                self.snapshot.note_branch_artifact(
                    branch_id, "probe", {"safe": safe,
                                         "findings": [f.code for f in findings]},
                )
        except WorldError as exc:
            safe = False
            findings = (TrialFinding("trial_error", str(exc)),)
        except Exception as exc:  # 探针失败按不安全处理（fail-closed）
            safe = False
            findings = (TrialFinding("trial_error", repr(exc)),)
        finally:
            self.snapshot.cleanup(branch_id)

        trial = TrialResult(
            safe=safe, findings=findings, coverage=coverage,
            branch_id=branch_id, cost=plan.cost,
            elapsed_ms=(time.perf_counter() - started) * 1000,
        )
        self.snapshot.note_ledger_only()
        return trial, ("commit" if safe else "abort")
