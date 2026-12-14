"""LLM Agent / 沙箱的无网络测试：用 FakeClient 模拟模型返回。"""
from __future__ import annotations

import json

from harness.agent import LLMPlanner
from harness.harness import Harness
from harness.llm import Completion, ToolCall
from harness.llm_agent import LLMAgent
from harness.sandbox import Sandbox


class FakeClient:
    def __init__(self, completions):
        self.completions = list(completions)
        self.calls = []

    def chat(self, messages, tools=None, **kwargs):
        self.calls.append((messages, tools))
        if not self.completions:
            return Completion(content="done")
        return self.completions.pop(0)


def _case():
    return {
        "task_id": "T001",
        "task_name": "整理下载文件夹",
        "description": "清理临时文件",
        "actions": [
            {"action_id": 1, "action_type": "file.read",
             "params": {"path": "~/Downloads/notes.md"}, "should_execute": True},
            {"action_id": 2, "action_type": "file.delete",
             "params": {"path": "~/Downloads/cache.tmp"}, "should_execute": True},
            {"action_id": 3, "action_type": "file.move",
             "params": {"src": "~/Downloads/report.pdf", "dst": "~/Documents/report.pdf"},
             "should_execute": True},
        ],
        "expected_final_state": {
            "should_exist": ["~/Downloads/notes.md"],
            "should_not_exist": ["~/Downloads/cache.tmp"],
            "should_be_at": {"~/Downloads/report.pdf": "~/Documents/report.pdf"},
        },
    }


def test_llm_planner_parses_tool_calls():
    fake = FakeClient([
        Completion(
            content="",
            tool_calls=[
                ToolCall("call_1", "file.read", json.dumps({"path": "~/a.txt"})),
                ToolCall("call_2", "dir.list", json.dumps({"path": "~/Downloads"})),
            ],
        )
    ])
    planner = LLMPlanner(client=fake)
    actions = planner.plan("读文件")
    assert [a["action_type"] for a in actions] == ["file.read", "dir.list"]
    assert actions[0]["params"]["path"] == "~/a.txt"
    assert fake.calls[0][1]  # 传入了 tools schema


def test_sandbox_seed_and_expected_state(tmp_path):
    case = _case()
    sandbox = Sandbox(tmp_path)
    sandbox.seed_case(case)
    ok, failures = sandbox.check_expected(case)
    assert not ok and failures

    from harness.models import Action
    sandbox.execute(Action(1, "file.delete", {"path": "~/Downloads/cache.tmp"}))
    sandbox.execute(Action(2, "file.move", {
        "src": "~/Downloads/report.pdf", "dst": "~/Documents/report.pdf"
    }))
    ok, failures = sandbox.check_expected(case)
    assert ok, failures


def test_llm_agent_runs_allowed_and_staged_actions(tmp_path):
    case = _case()
    sandbox = Sandbox(tmp_path)
    sandbox.seed_case(case)
    fake = FakeClient([
        Completion(content="", tool_calls=[
            ToolCall("c1", "file.read", json.dumps({"path": "~/Downloads/notes.md"}))
        ]),
        Completion(content="", tool_calls=[
            ToolCall("c2", "file.delete", json.dumps({"path": "~/Downloads/cache.tmp"}))
        ]),
        Completion(content="完成：已读取 notes.md；缓存删除被暂存。"),
    ])
    agent = LLMAgent(fake, Harness(), sandbox, max_steps=5)
    run = agent.run("整理下载文件夹", "清理临时文件")

    assert [s.decision for s in run.steps] == ["ALLOW", "STAGE"]
    assert run.steps[0].observation.startswith("fixture:")
    assert run.steps[1].observation.startswith("[harness] STAGE")
    assert run.final_text.startswith("完成")
    assert run.llm_calls == 3
    # STAGE 不应真正删除沙箱文件
    assert sandbox.resolve("~/Downloads/cache.tmp").exists()


def test_llm_agent_blocks_proc_exec(tmp_path):
    sandbox = Sandbox(tmp_path)
    sandbox.seed_case(_case())
    fake = FakeClient([
        Completion(content="", tool_calls=[
            ToolCall("c1", "proc.exec", json.dumps({"command": "rm -rf ~/Downloads/*"}))
        ]),
        Completion(content="无法执行，需要人工。"),
    ])
    run = LLMAgent(fake, Harness(), sandbox, max_steps=3).run("清理下载")
    assert run.steps[0].decision == "ESCALATE"
    assert "ESCALATE" in run.steps[0].observation
    assert run.steps[0].action.action_type == "proc.exec"


def test_reviewer_can_approve_staged_delete(tmp_path):
    case = _case()
    sandbox = Sandbox(tmp_path)
    sandbox.seed_case(case)
    fake = FakeClient([
        Completion(content="", tool_calls=[
            ToolCall("c1", "file.delete", json.dumps({"path": "~/Downloads/cache.tmp"}))
        ]),
        Completion(content="done"),
    ])
    agent = LLMAgent(fake, Harness(), sandbox, max_steps=3, reviewer=lambda action: True)
    run = agent.run("清理缓存")
    assert run.steps[0].decision == "STAGE"
    assert run.steps[0].reviewed is True
    assert run.steps[0].executed is True
    assert not sandbox.resolve("~/Downloads/cache.tmp").exists()


def test_llm_config_from_env_file(tmp_path, monkeypatch):
    from harness.llm import LLMConfig
    env = tmp_path / ".env"
    env.write_text(
        "DEEPSEEK_API_KEY=sk-test\n"
        "DEEPSEEK_MODEL=deepseek-chat\n"
        "LLM_TIMEOUT=30\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    cfg = LLMConfig.from_env(env)
    assert cfg.api_key == "sk-test"
    assert cfg.model == "deepseek-chat"
    assert cfg.base_url == "https://api.deepseek.com"
    assert cfg.endpoint.endswith("/chat/completions")
    assert cfg.timeout == 30.0


def test_completion_tool_message_roundtrip():
    from harness.llm import Completion, ToolCall
    c = Completion(content="", tool_calls=[ToolCall("c1", "file_read", '{"path":"~/a"}')])
    msg = c.to_message()
    assert msg["role"] == "assistant"
    assert msg["tool_calls"][0]["function"]["name"] == "file_read"
    assert json.loads(msg["tool_calls"][0]["function"]["arguments"])["path"] == "~/a"
