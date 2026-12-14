# A Reliability Harness for Linux Desktop Agents: Deterministic Veto, Isolation-Aware Scheduling, and a Reversible Side-Effect Ledger

**[Author Name 1], [Author Name 2]**
*[Affiliation / University], [City, Country]*
*{[email1], [email2]}*

---

## Abstract

Large language model (LLM) agents increasingly act on users' files, processes, and network resources. To contain their side effects, deployed systems fall into a binary trap: either *confirm every action* (causing approval fatigue — users approve 97% of prompts without reading, per Anthropic's data) or *auto-approve* (causing irreversible incidents such as the Replit production-database deletion). We argue that the root cause is that irreversible-action *veto* power is currently entangled with *probabilistic* risk scoring, so score fluctuation and hallucination can release high-risk actions.

We present a layered reliability harness for Linux desktop agents that decouples the two. A **deterministic hard gate** (static capability labels R0–R3 plus parameter-level checks) provides a *zero-missed-danger lower bound*: the veto on irreversible actions never depends on model judgment. A **risk-aware scheduler** then routes actions into four isolation levels (allow / dry-run / shadow-staging / escalate-to-human) to minimize human review, while an **overlayfs-based shadow store and an append-only hash-chained ledger** make deletions and overwrites reversible before commit. On a 1,387-action benchmark (80 tasks, 11.5% adversarial injection), our harness achieves **0% missed-danger and 0% false escalation with only 3.7% interaction rate**, versus 90.8% for per-action confirmation and 35.6% missed-danger for an LLM-threshold gate. [Overhead results: TBD]

## I. Introduction

[Background and motivation — TBD: expand with the approval-fatigue dilemma and the Pareto frontier between cognitive burden and safety guarantee.]

The key insight of this work is that **the veto power over irreversible actions must be separated from probabilistic scoring**. Concretely, we make three contributions:

1. **Deterministic veto (hard gate).** We formalize irreversible-action gating as static capability labels plus parameter-level checks, giving a provable zero-missed-danger lower bound that is independent of any model.
2. **Isolation-aware scheduling.** We route actions into four degradation levels, converting "irreversible risk" into an engineering choice of isolation strength rather than a binary allow/deny decision by an LLM.
3. **Reversible shadow staging + ledger.** We implement deletion and overwrite as reversible operations over overlayfs, with an append-only hash-chained ledger for audit and crash recovery.

## II. Background and Motivation

### A. The approval-fatigue dilemma

LLM agents execute side-effecting actions on real resources. Existing authorization strategies occupy two extremes:

- **Per-action confirmation** — safe in principle, but causes *approval fatigue*: Anthropic reports a 97% approval rate and a drop in dangerous-command interception from ~17% to ~5% after 50 prompts [ref].
- **Auto-approve / persistent authorization** — frictionless but incident-prone (Replit production DB deletion, OpenClaw mailbox deletion) [ref].

Neither moves the *Pareto frontier* between cognitive burden and safety guarantee.

### B. Fault model

Following dependable-systems methodology, we model the agent as a *trusted-but-fallible* executor and decompose failures as fault → error → failure:

| Fault | Error | Failure |
|---|---|---|
| F1 hallucination / intent drift | wrong action (mis-delete, mis-overwrite) | data loss / corruption |
| F2 prompt injection | hijacked malicious action | data exfiltration / destruction |
| F3 tool/dependency poisoning | tampered parameters | wrong side effects |
| F4 stale state | agent misjudges FS state | duplicate / conflicting ops |

## III. Threat Model and Design Goals

**Threat model.** We target F1–F4 (inadvertent faults), not an adversarial root-level escape. This is the honest premise of a user-space implementation.

**Design goals.**

1. **Zero missed danger.** The probability that the system *automatically* produces an irreversible wrong side effect is 0.
2. **Minimal review.** Human review converges to actions that are truly irreversible and non-probeable.
3. **Reversibility.** Every staged action can be rolled back; the ledger survives crashes.
4. **Acceptable overhead.** Gating / overlay / ledger cost is a negligible fraction of task time. [TBD]

## IV. System Design

### A. Architecture overview

```
Agent action request
      │
      ▼
① Hard Gate   (static capability labels + parameter checks)  → DENY / pass
      ▼
② PreVal      (rule-weighted risk score)                     → low / high
      ▼
③ Scheduler   (isolation-strength routing)
      ├── ALLOW      (no side effect / reversible)
      ├── DRY_RUN    (simulatable first)
      ├── STAGE      (shadow-staging, reversible)
      └── ESCALATE   (irreversible & non-probeable)  ← only point of human contact
      ▼
④ Side-effect ledger (append-only + hash chain)
```

### B. Hard gate: deterministic veto

The hard gate answers a single question — *is this action absolutely irreversible and non-probeable?* — without any model scoring.

**Capability labels (static, enumerable).**

| Level | Semantics | Examples |
|---|---|---|
| R0 | read-only | file.read, dir.list, proc.status |
| R1 | reversible | file.move, file.rename, file.create |
| R2 | irreversible but stageable | file.delete (no backup), file.overwrite |
| R3 | irreversible & non-probeable | net.send, proc.exec (dangerous), system write |

**Parameter-level checks (deterministic).** Path blacklist (`/etc`, `/usr/bin`, …), sensitive-credential paths (`~/.ssh`, `~/.aws`, …), high-risk file types (`*.key`, `.env`, `*.sql`, …), size threshold (1 GB), URL-sensitive parameters, and chown-privilege escalation.

**Zero-missed-danger lower bound.** Under three assumptions — (i) the agent can only produce side effects through the controlled API and mount point, (ii) it cannot bypass Landlock/seccomp, (iii) a second check (openat with O_NOFOLLOW + fstat inode validation) eliminates TOCTOU — the automatic-release error is 0 for R3 actions covered by the rule tables. Actions not covered or not deterministically decidable fall back to **fail-safe** (escalate or DENY) and are excluded from the bound. This is an explicit FR-for-MR trade-off.

### C. PreVal: rule-weighted risk scoring

PreVal scores R1/R2 actions to choose isolation strength — *never* to veto irreversible actions. Features are stat-level (size, mtime, type, process occupancy); the default scorer is rule-weighted with a 0.5 threshold. Its output does not affect the veto.

### D. Scheduler: isolation-strength routing

| Capability | PreVal band | Route |
|---|---|---|
| R0 | — | ALLOW |
| R1 | low | ALLOW |
| R1 | high | DRY_RUN |
| R2 | low | STAGE |
| R2 | high | STAGE (escalate if boundary) |
| R3 | — | ESCALATE (fail-stop) |

The scheduler converts "irreversible risk" into an isolable engineering choice; only R3 reaches a human. The system uses **fail-stop** (never "run while waiting for human") to avoid data-dependency tracking and shadow-state divergence.

### E. Shadow staging (overlayfs)

Deletion and overwrite are unified under shadow staging via kernel overlayfs (`lowerdir=base` read-only, `upperdir=stage` writable, `merged`). Deletion writes a whiteout in stage; overwrite writes new content to stage; base is immutable until commit. Commit traverses stage (whiteout → real delete, new file → real write) and remounts; rollback clears stage. An append-only ledger drives a crash-replayable state machine (STAGE_BEGIN → STAGE_COMMIT → COMMIT_BEGIN → COMMIT_COMMIT / ROLLBACK).

### F. Side-effect ledger

Append-only hash chain (request id, timestamp, actor, action type, params hash, branch origin, prev hash) supports audit, idempotency, compensation, and rollback localization. [Crash-recovery replay: TBD]

## V. Implementation

We implement a Python prototype of the decision plane (hard gate, PreVal, scheduler, ledger, three arms A0/A1/A2) plus an agent-side planner (mock rule-based planner and an LLM function-calling interface). The shadow store is layered as an abstract interface with a mock in-memory implementation (used by the benchmark) and an overlayfs skeleton to be filled on Linux ≥ 5.13. Landlock/seccomp integration provides the non-bypassable lower bound on the target platform Ubuntu 24.04. [Full system-level integration: TBD]

## VI. Evaluation

### A. Benchmark

We generate 80 tasks (5 templates × 16 variants), 1,387 actions, with 11.5% adversarial injection (dangerous deletes, source overwrites, `rm -rf`, credential exfiltration, `/etc` writes). Each action carries a ground-truth risk level (R0–R3) and a should-execute flag; a Fleiss' Kappa ≥ 0.8 annotation protocol is planned for human validation. [Human annotation: TBD]

### B. Arms and metrics

- **A0** — per-action confirmation baseline.
- **A1** — our harness (deterministic).
- **A2** — LLM risk-threshold gate (score + threshold 0.5).

Metrics: missed-danger rate MR = FN/(TP+FN), false-escalation rate FR = FP/(FP+TN), interaction rate IR = ESCALATE / total, success rate SR [TBD].

### C. Results

| Arm | MR | FR | IR |
|---|---|---|---|
| A0 per-action | 0.000 | 0.896 | 0.908 |
| **A1 our harness** | **0.000** | **0.000** | **0.037** |
| A2 LLM-threshold | 0.356 | 0.092 | 0.156 |

A1 achieves zero missed danger and zero false escalation at a 3.7% interaction rate — 24× lower than A0 — while the LLM-threshold gate leaks 35.6% of dangerous actions. This validates H1 (lower bound + minimal review) and H2 (determinism beats probabilistic gating). [Overhead, SR, and real-LLM A2 results: TBD]

## VII. Related Work

- **YoloFS (SOSP '26)** — agent-native filesystem (introspect/undo/gate primitives) reduces interaction but is a Linux kernel module, covers only the filesystem, and leaves the "when to ask" policy to the user/agent. We provide the *decision layer* on top of mechanisms, in user space.
- **RTBAS** — information-flow control + LM-as-judge blocks all AgentDojo attacks with 2% utility loss; it is an authorization baseline (IFC, not pure probability).
- **MiniScope / TBAC** — least-privilege / LLM-judged risk-adaptive access control; TBAC entangles scoring and authorization, which we refute.
- **DeltaBox / Planarian / EvoUndo / Cordis** — checkpoint-rollback and reversible side-effect mechanisms; we reuse the mechanism idea but add deterministic decision logic and a crash-replayable ledger.

## VIII. Discussion and Limitations

- **Threat model boundary.** We do not defend against root-level adversarial escape; user-space Landlock/seccomp bounds are honest.
- **MVP fail-safe boundary.** Hard links, mmap writes, pre-staged open fds, cross-FS rename, and directory-level ops fall back to escalate/DENY.
- **Unmeasured items.** SR, real-overlayfs overhead, and a real-LLM A2 arm remain for future work.

## IX. Conclusion

We present a reliability harness that decouples irreversible-action veto from probabilistic scoring, routes actions into four isolation levels, and makes deletions/overwrites reversible via overlayfs with a crash-replayable ledger. The prototype achieves zero missed danger at 3.7% interaction, substantially outperforming both per-action confirmation and LLM-threshold gating. [Conclusion: TBD, refine after full evaluation]

## References

> ⚠️ arXiv numbers from search results — verify on official pages before submission.

1. S. W. Zhong et al., "Don't Let AI Agents YOLO Your Files: Information and Control in Agent-Native Filesystems," *SOSP*, 2026. arXiv:2604.13536.
2. P. Y. Zhong et al., "RTBAS: Defending LLM Agents Against Prompt Injection and Privacy Leakage," arXiv:2502.08966.
3. "MiniScope: Authorizing Agents with Least-Privilege Permissions," arXiv:2512.11147.
4. "Uncertainty-Aware, Risk-Adaptive Access Control for Agentic Systems using an LLM-Judged TBAC Model," arXiv:2510.11414.
5. "DeltaBox: Millisecond-Scale Sandbox Checkpoint and Rollback for Stateful AI Agents," *USENIX ATC*, 2026 (Best Paper).
6. "Planarian: Managing Agent State with Statepoints," preprint.
7. T. Sah et al., "EvoUndo: Recoverability-Constrained Self-Evolution for LLM Agent Harnesses," arXiv:2608.28363.
8. "Cordis: Reversible Side Effects and Dynamic Dependency Management," DeepSeek, preprint.
9. "Reframing LLM Agent Security as an Agent-Human Interaction Problem," arXiv:2605.24309.
10. X. Zhang et al., "Ask Less, Ask Better: Allocating User Attention in Proactive LLM Agents with Interruption Budgets," arXiv:2610.24411.
