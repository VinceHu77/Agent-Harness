"""持久化账本：重放、查询、幂等、尾部截断、篡改检测。"""
from __future__ import annotations

import json

import pytest

from harness.ledger import Ledger, LedgerCorruptError


def test_persistent_ledger_reload_and_query(tmp_path):
    path = tmp_path / "ledger.jsonl"
    with Ledger(path) as led:
        led.append("agent", "file.delete", {"path": "~/a"})
        led.append("user", "file.move", {"src": "~/a", "dst": "~/b"})
        h = led.append_event("COMMIT_BEGIN", actor="harness", action_type="file.delete")
        assert led.recover()["records"] == 3
        assert led.verify()

    with Ledger(path) as led2:
        assert len(led2) == 3
        assert led2.verify()
        assert led2.query(actor="agent")[0]["action_type"] == "file.delete"
        assert led2.query(event="COMMIT_BEGIN")[0]["hash"] == h
        assert led2.seen({"path": "~/a"})
        assert not led2.seen({"path": "~/c"})


def test_partial_tail_is_truncated_on_reload(tmp_path):
    path = tmp_path / "ledger.jsonl"
    with Ledger(path) as led:
        led.append("agent", "file.delete", {"path": "~/a"})
    with open(path, "a", encoding="utf-8") as f:
        f.write('{"request_id": "2", "broken":')

    with Ledger(path) as led2:
        assert led2.truncated_tail is True
        assert len(led2) == 1
        assert led2.verify()
        # 追加后仍然是合法链
        led2.append("agent", "file.move", {"src": "~/a", "dst": "~/b"})
        assert led2.verify()


def test_disk_tamper_is_rejected(tmp_path):
    path = tmp_path / "ledger.jsonl"
    with Ledger(path) as led:
        led.append("agent", "file.delete", {"path": "~/a"})
        led.append("agent", "file.move", {"src": "~/a", "dst": "~/b"})

    lines = path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[0])
    record["actor"] = "tampered"
    lines[0] = json.dumps(record, ensure_ascii=False, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(LedgerCorruptError):
        Ledger(path)


def test_harness_uses_empty_persistent_ledger(tmp_path):
    from harness.harness import Harness
    from harness.models import Action

    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path)
    h = Harness(ledger=ledger)
    h.process(Action(1, "file.read", {"path": "~/a"}))
    assert len(ledger) == 1
    ledger.close()
    assert Ledger(path).verify()
