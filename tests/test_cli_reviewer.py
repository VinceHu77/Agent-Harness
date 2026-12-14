"""CLI batch reviewer 测试。"""
from __future__ import annotations

from harness.cli_reviewer import CLIReviewer
from harness.models import Action


def test_cli_review_approve_and_reject():
    answers = iter(["y", "n"])
    lines = []
    reviewer = CLIReviewer(input_fn=lambda prompt: next(answers), output_fn=lines.append)
    actions = [
        Action(1, "file.delete", {"path": "~/a"}),
        Action(2, "file.overwrite", {"path": "~/b"}),
    ]
    decisions = reviewer.review(actions)
    assert decisions == {1: True, 2: False}
    assert any("批量 review" in line for line in lines)


def test_cli_confirm_eof_rejects():
    def boom(prompt):
        raise EOFError
    assert CLIReviewer(input_fn=boom, output_fn=lambda x: None).confirm(
        Action(1, "proc.exec", {"command": "x"})
    ) is False


def test_cli_reviewer_stats():
    answers = iter(["y", "n"])
    reviewer = CLIReviewer(input_fn=lambda prompt: next(answers), output_fn=lambda x: None)
    reviewer.review([Action(1, "file.delete", {}), Action(2, "file.overwrite", {})])
    stats = reviewer.stats()
    assert stats["actions"] == 2
    assert stats["approved"] == 1
    assert stats["rejected"] == 1
    assert stats["total_seconds"] >= 0
