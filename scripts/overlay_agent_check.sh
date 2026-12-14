#!/usr/bin/env bash
# 在特权容器里验证 LLMAgent + OverlayFSShadowStore 的批量 review 集成。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if ! command -v docker >/dev/null 2>&1; then
  echo "docker 不可用，跳过" >&2
  exit 0
fi

docker run --rm --privileged -e HOME=/home/user -e PYTHONDONTWRITEBYTECODE=1 -v "$ROOT":/app -w /app python:3.12-alpine sh -lc '
set -e
mkdir -p /mnt/ovl
mount -t tmpfs tmpfs /mnt/ovl
python3 - <<"PY"
import json
from harness.harness import Harness
from harness.llm import Completion, ToolCall
from harness.llm_agent import LLMAgent
from harness.models import Action
from harness.shadow_store import OverlayFSShadowStore

class FakeClient:
    def __init__(self):
        self.calls = 0
    def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return Completion(content="", tool_calls=[
                ToolCall("c1", "file_delete", json.dumps({"path": "~/a.txt"}))
            ])
        return Completion(content="done")

class Reviewer:
    def review(self, actions):
        return {a.action_id: True for a in actions}
    def confirm(self, action):
        return True

case = {
    "actions": [{"action_type": "file.delete", "params": {"path": "~/a.txt"}}],
    "expected_final_state": {"should_not_exist": ["~/a.txt"]},
}
store = OverlayFSShadowStore(
    "/mnt/ovl/base", "/mnt/ovl/stage", "/mnt/ovl/work", "/mnt/ovl/merged",
    auto_mount=False,
)
store.seed_case(case)
agent = LLMAgent(FakeClient(), Harness(shadow_store=store), store.sandbox,
                 max_steps=3, reviewer=Reviewer())
run = agent.run("删除 a.txt")
assert run.steps[0].decision == "STAGE"
assert run.steps[0].executed is True
assert not (store.base_dir / "home" / "user" / "a.txt").exists()
assert not (store.merged_dir / "home" / "user" / "a.txt").exists()
store.close()
print("OVERLAY_AGENT_OK")
PY
umount /mnt/ovl
'
