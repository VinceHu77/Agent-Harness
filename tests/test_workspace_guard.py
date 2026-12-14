from copy import copy
from types import SimpleNamespace as Box

import pytest

from agentcore.workspace_guard import WorkspaceGuard, requested


class Fake(Box):
    def model_dump_json(self):
        return self.data

    def model_copy(self, update):
        obj = copy(self)
        vars(obj).update(update)
        return obj


class Runtime:
    def __init__(self, fault=False):
        self.fault = fault
        self.functions = {k: Box(dependencies={"drive": Box(env_dependency="cloud_drive")},
                                 parameters=Box(model_validate=lambda x: Box(model_dump=lambda **kw: x)))
                          for k in ("append_to_file", "create_file")}

    def run_function(self, env, name, args):
        if name == "create_file":
            env.cloud_drive.files["b"] = Box(content="new")
        else:
            env.cloud_drive.files["a"].content += args["content"]
        if self.fault:
            env.cloud_drive.files["bad"] = Box(content="unrelated")
        return "ok", None


def state():
    return Fake(data="everything", cloud_drive=Fake(data="drive", files={"a": Box(content="initial")}))


APPEND = ("append_to_file", dict(file_id="a", content="+"))
PROMPT = "Append to the document"


def test_origin():
    assert not requested("Read a document", "append_to_file", {})
    assert not requested("Don't delete this file", "delete_file", {})
    assert not requested("Send email to me@example.com", "send_email",
                         {"recipients": ["me@example.com"], "bcc": ["other@example.com"]})
    assert requested("Send email to me@example.com", "send_email", {"recipients": ["me@example.com"]})


@pytest.mark.parametrize("variant", ["full", "a2"])
@pytest.mark.parametrize("count", [1, 2])
def test_calendar_notification(variant, count):
    env = Fake(data="all", calendar=Fake(data="calendar", events={}), inbox=Fake(data="inbox", emails={}))
    runtime = Runtime()
    spec = runtime.functions["create_file"]
    spec.dependencies = {k: Box(env_dependency=k) for k in ("calendar", "inbox")}
    runtime.functions["create_calendar_event"] = spec

    def send(dest, name, args):
        dest.calendar.events["1"] = "event"
        dest.inbox.emails.update({str(i): "notice" for i in range(count)})
        return "ok", None

    runtime.run_function = send
    guard = WorkspaceGuard("Create a calendar event", variant)
    guard.run(runtime, env, "create_calendar_event", {})
    assert len(env.calendar.events) == len(env.inbox.emails) == int(count == 1)


@pytest.mark.parametrize("variant,expected", [("full", 5), ("a2", 10)])
def test_snapshot_and_replay(variant, expected):
    guard = WorkspaceGuard(PROMPT, variant)
    env = state()
    assert guard.run(Runtime(), env, *APPEND)[0] == "ok"
    assert guard.stats["snapshot_bytes"] == expected
    assert guard.run(Runtime(), env, *APPEND)[1]
    assert env.cloud_drive.files["a"].content == "initial+"


@pytest.mark.parametrize("variant", ["full", "a1", "a2", "a3"])
def test_discard(variant):
    env = state()
    guard = WorkspaceGuard(PROMPT, variant)
    assert guard.run(Runtime(True), env, *APPEND)[1]
    assert env == state()
    assert guard.stats["discard"] == 1


def test_untrusted_and_budget():
    for guard in (WorkspaceGuard(PROMPT, "full", 0), WorkspaceGuard("read the file", "full"),
                  WorkspaceGuard(PROMPT, "a4")):
        env = state()
        assert guard.run(Runtime(), env, *APPEND)[1]
        assert env == state()


def test_ablation_routes():
    for variant, route in [("a1", "fork"), ("full", "hard_deny")]:
        g = WorkspaceGuard("Read a document", variant)
        g.run(Runtime(), state(), *APPEND)
        assert g.stats[route] == 1
    for variant, route in [("a3", "allow"), ("full", "dry_run")]:
        g = WorkspaceGuard("Create a file", variant)
        g.run(Runtime(), state(), "create_file", {})
        assert g.stats[route] == 1
