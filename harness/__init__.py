"""面向 Linux 桌面 Agent 的可靠性 Harness。

三层门控（硬门控 → PreVal → 调度）+ 副作用账本 + 影子暂存。
"""
from .agent import (
    Agent,
    LLMPlanner,
    MockPlanner,
    Planner,
    TOOL_SCHEMAS,
    TOOLS,
)
from .arms import ArmA1, ArmA2, MockLLMScorer, arm_a0
from .hard_gate import HardGate
from .harness import Harness
from .ledger import Ledger
from .llm import ChatClient, Completion, LLMConfig, LLMError, ToolCall
from .llm_agent import AgentRun, AgentStep, LLMAgent
from .models import Action, Decision, GateResult, PrevalResult, RiskLevel, Verdict
from .preval import PreVal
from .sandbox import Sandbox, SandboxError
from .scheduler import Scheduler
from .shadow_store import MockShadowStore, OverlayFSShadowStore, ShadowStore
from .user_interface import OracleUser, UserInterface

__all__ = [
    "Action", "Decision", "RiskLevel", "Verdict", "GateResult", "PrevalResult",
    "HardGate", "PreVal", "Scheduler", "Ledger",
    "ShadowStore", "MockShadowStore", "OverlayFSShadowStore",
    "UserInterface", "OracleUser",
    "Harness", "ArmA1", "ArmA2", "MockLLMScorer", "arm_a0",
    "Agent", "Planner", "MockPlanner", "LLMPlanner", "TOOLS", "TOOL_SCHEMAS",
    "ChatClient", "Completion", "LLMConfig", "LLMError", "ToolCall",
    "LLMAgent", "AgentRun", "AgentStep", "Sandbox", "SandboxError",
]
