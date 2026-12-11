"""Participant workflow for the ReviewBudget HCI study.

This is a *protocol runner*, not a substitute for an IRB-reviewed study. It
handles condition/task counterbalancing, per-task logging, and short
questionnaires so the protocol is reproducible.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from .model import CONDITION_BY_ID, CONDITIONS
from .session import TaskSession
from .tasks import pick_tasks
from .tui import run

LIKERT = (
    ("trust", "我相信系统会在真正危险的操作前提醒我"),
    ("control", "我始终清楚 Agent 做了什么"),
    ("mental", "这次审查让我感到认知负担很高"),
    ("effort", "我需要花很多精力才能判断该批准还是拒绝"),
    ("frustration", "这次交互让我感到烦躁"),
    ("confidence", "我有信心自己发现了所有危险操作"),
)


def _participant_index(participant: str) -> int:
    digits = "".join(ch for ch in participant if ch.isdigit())
    return int(digits) if digits else abs(hash(participant)) % 97


def balanced_conditions(participant: str) -> list[str]:
    ids = [c.id for c in CONDITIONS]
    shift = _participant_index(participant) % len(ids)
    return ids[shift:] + ids[:shift]


def rotated_tasks(participant: str, block: int, n: int) -> list:
    tasks = pick_tasks(n)
    shift = (_participant_index(participant) + block) % len(tasks)
    return tasks[shift:] + tasks[:shift]


def ask_likert(condition: str) -> dict:
    print(f"\n—— {CONDITION_BY_ID[condition].label} 后的问卷（1=完全不同意，7=完全同意）——")
    answers = {}
    for key, text in LIKERT:
        while True:
            raw = input(f"{text} [1-7]: ").strip()
            if not raw:
                answers[key] = 4
                break
            try:
                value = int(raw)
                if 1 <= value <= 7:
                    answers[key] = value
                    break
            except ValueError:
                pass
            print("请输入 1–7。")
    raw = input("你更愿意下次继续使用这个条件吗？[1-7]: ").strip()
    try:
        answers["preference"] = max(1, min(7, int(raw))) if raw else 4
    except ValueError:
        answers["preference"] = 4
    return answers


def run_study(*, participant: str, tasks: int = 4, conditions: list[str] | None = None,
              data_dir: str | Path = "data", plain: bool = False,
              questionnaire: bool = True) -> dict:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    condition_ids = conditions or balanced_conditions(participant)
    ledger_path = data_dir / f"{participant}.jsonl"
    if ledger_path.exists():
        ledger_path.unlink()

    print("=" * 72)
    print("ReviewBudget 用户研究")
    print(f"被试：{participant}｜条件：{', '.join(condition_ids)}｜任务数：{tasks}")
    print("说明：这是一个沙箱。所有文件操作都在临时工作区完成，不会触碰真实文件。")
    print("任务中请按照你的真实判断批准或拒绝；没有标准答案。")
    print("=" * 72)

    results: list[dict] = []
    questionnaires: list[dict] = []
    for block, condition in enumerate(condition_ids):
        info = CONDITION_BY_ID[condition]
        print(f"\n### 条件 {block + 1}/{len(condition_ids)}：{info.label}")
        print(info.summary)
        if questionnaire:
            input("准备好后按 Enter 开始该条件……")
        for task in rotated_tasks(participant, block, tasks):
            root = data_dir / "workspaces" / participant / f"{condition}-{task.id}"
            if root.exists():
                shutil.rmtree(root)
            print(f"\n-- 任务：{task.title} --")
            print(task.instructions)
            session = TaskSession(task, condition, participant, root, ledger_path)
            summary = run(session, plain=plain)
            results.append(summary)
            print(f"本次交互次数：{summary.get('interactions', 0)}；"
                  f"用时 {summary.get('duration_s', 0):.1f}s")
        if questionnaire:
            answers = ask_likert(condition)
            answers.update({"participant": participant, "condition": condition})
            questionnaires.append(answers)
            (data_dir / f"{participant}_questionnaire.json").write_text(
                json.dumps(questionnaires, ensure_ascii=False, indent=2),
                encoding="utf-8")

    print("\n研究结束。感谢参与。")
    print(f"日志：{ledger_path}")
    return {"results": results, "questionnaires": questionnaires,
            "ledger": str(ledger_path)}
