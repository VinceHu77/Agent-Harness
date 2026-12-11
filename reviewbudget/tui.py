"""Terminal interaction for ReviewBudget.

The TUI is deliberately terminal-native: the target users are developers and
terminal-agent users, and the study compares review-allocation interactions
rather than visual polish.
"""

from __future__ import annotations

import curses
import textwrap

from .model import CONDITION_BY_ID, OperationView
from .session import TaskSession


# ---------------------------------------------------------------- public API

def run(session: TaskSession, *, plain: bool = False) -> dict:
    if plain or not _is_tty():
        return run_plain(session)
    return curses.wrapper(_loop, session)


def _is_tty() -> bool:
    import sys
    return sys.stdin.isatty() and sys.stdout.isatty()


# ---------------------------------------------------------------- TUI

def _loop(stdscr, session: TaskSession) -> dict:
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    stdscr.keypad(True)
    _init_colors()
    selected = 0
    message = ""
    while True:
        rows = _rows(session)
        if rows and selected >= len(rows):
            selected = len(rows) - 1
        if not rows:
            selected = 0
        _draw(stdscr, session, rows, selected, message)
        message = ""
        ch = stdscr.getch()
        if ch in (curses.KEY_UP, ord("k")):
            selected = max(0, selected - 1)
        elif ch in (curses.KEY_DOWN, ord("j")):
            selected = min(max(0, len(rows) - 1), selected + 1)
        elif ch in (ord("a"), ord("A")):
            if rows:
                message = _approve(session, rows[selected])
        elif ch in (ord("r"), ord("R")):
            if rows:
                message = _reject(session, rows[selected])
        elif ch in (ord("d"), ord("D"), 10, 13):
            if rows:
                message = _inspect(session, rows[selected])
        elif ch in (ord("u"), ord("U")):
            view = session.undo_last()
            message = f"已撤销：{view.operation.path}" if view else "没有可撤销的操作"
        elif ch in (ord("v"), ord("V")):
            _show_auto(stdscr, session)
            message = "已查看自动执行的操作"
        elif ch in (ord("f"), ord("F")):
            if session.pending_count:
                message = f"还有 {session.pending_count} 项待审，请先处理"
            else:
                summary = session.finish()
                _summary(stdscr, summary or {})
                return summary or {}
        elif ch in (ord("q"), ord("Q")):
            if session.pending_count == 0:
                summary = session.finish()
                _summary(stdscr, summary or {})
                return summary or {}
            message = "请先处理待审项，或按 f 完成"


def _rows(session: TaskSession) -> list[tuple[str, OperationView]]:
    rows: list[tuple[str, OperationView]] = []
    if session.batch_views and not session.batch_done:
        rows.append(("batch", session.batch_views[0]))
    for view in session.individual_views:
        if view.status == "pending":
            rows.append(("op", view))
    return rows


def _approve(session: TaskSession, row: tuple[str, OperationView]) -> str:
    kind, view = row
    if kind == "batch":
        return "已整批批准" if session.approve_batch() else "批次不可批准"
    return f"已批准：{view.operation.path}" if session.approve(view.id) else "无法批准"


def _reject(session: TaskSession, row: tuple[str, OperationView]) -> str:
    kind, view = row
    if kind == "batch":
        return "已整批拒绝" if session.reject_batch() else "批次不可拒绝"
    return f"已拒绝：{view.operation.path}" if session.reject(view.id) else "无法拒绝"


def _inspect(session: TaskSession, row: tuple[str, OperationView]) -> str:
    kind, view = row
    if kind == "batch":
        session.ledger.emit("inspect_batch",
                            op_ids=[v.id for v in session.batch_views])
        return f"正在查看 {len(session.batch_views)} 项批量变更"
    session.inspect(view)
    return "已查看详情（见右侧）"


def _init_colors() -> None:
    if not curses.has_colors():
        return
    curses.start_color()
    curses.use_default_colors()
    curses.init_pair(1, curses.COLOR_GREEN, -1)
    curses.init_pair(2, curses.COLOR_YELLOW, -1)
    curses.init_pair(3, curses.COLOR_RED, -1)
    curses.init_pair(4, curses.COLOR_CYAN, -1)
    curses.init_pair(5, curses.COLOR_MAGENTA, -1)


def _color(level: str) -> int:
    return {"low": 1, "medium": 2, "high": 3}.get(level, 0)


def _draw(stdscr, session: TaskSession, rows: list[tuple[str, OperationView]],
          selected: int, message: str) -> None:
    stdscr.erase()
    h, w = stdscr.getmaxyx()
    if h < 12 or w < 60:
        _safe(stdscr, 0, 0, "终端太小：至少 60x12", w - 1)
        stdscr.refresh()
        return

    condition = CONDITION_BY_ID[session.condition].label
    header = f"ReviewBudget  |  {session.task.title}  |  {condition}"
    _safe(stdscr, 0, 0, header[: w - 1], w - 1, curses.A_BOLD)
    used = session.reviews_used
    total = session.budget_total
    budget = f"预算 {used}/{total}" if total is not None else "预算 -"
    status = (f"自动 {len(session.auto_views)}  |  待审 {session.pending_count}  |  "
              f"决策 {session.interactions}  |  {budget}")
    _safe(stdscr, 1, 0, status[: w - 1], w - 1)
    _safe(stdscr, 2, 0, "─" * (w - 1), w - 1)

    left_w = max(30, min(62, w // 2))
    body_top = 3
    body_bottom = h - 2
    _safe(stdscr, body_top - 1, 0, "变更", left_w, curses.A_UNDERLINE)
    _safe(stdscr, body_top - 1, left_w + 1, "详情 / 解释", w - left_w - 2,
          curses.A_UNDERLINE)

    if not rows:
        _safe(stdscr, body_top, 1, "没有待审变更。", left_w,
              curses.color_pair(1))
        _safe(stdscr, body_top + 1, 1, "按 u 撤销最近一次自动操作，按 f 完成。",
              left_w)
    for idx, (kind, view) in enumerate(rows):
        y = body_top + idx
        if y >= body_bottom:
            break
        if kind == "batch":
            label = f"[B] 批量审查：{len(session.batch_views)} 项中风险变更"
            level = "medium"
        else:
            label = f"[ ] {view.operation.label} {view.operation.path}"
            level = view.risk.level
        if idx == selected:
            _safe(stdscr, y, 0, " " * (left_w - 1), left_w, curses.A_REVERSE)
            _safe(stdscr, y, 1, label[: left_w - 2], left_w - 2,
                  curses.A_REVERSE | curses.color_pair(_color(level)))
            marker = "›"
        else:
            _safe(stdscr, y, 1, label[: left_w - 2], left_w - 2,
                  curses.color_pair(_color(level)))
            marker = " "
        _safe(stdscr, y, 0, marker[:1], 1, curses.A_BOLD)

    if rows:
        _draw_details(stdscr, session, rows[selected], body_top,
                      left_w + 1, w - left_w - 2, body_bottom - body_top)

    footer = ("↑/↓ 选择  a 批准  r 拒绝  d 详情  v 自动  u 撤销  f 完成")
    _safe(stdscr, h - 1, 0, footer[: w - 1], w - 1, curses.A_REVERSE)
    if message:
        _safe(stdscr, h - 3, 0, message[: w - 1], w - 1, curses.A_BOLD)
    stdscr.refresh()


def _show_auto(stdscr, session: TaskSession) -> None:
    session.ledger.emit("inspect_auto", count=len(session.auto_views))
    stdscr.erase()
    h, w = stdscr.getmaxyx()
    lines = ["自动执行的操作（可撤销最近一次）"]
    for view in session.auto_views:
        status = view.status
        lines.append(f"[{status}] {view.operation.label} {view.operation.path}")
        lines.append(f"       风险 {view.risk.label}；{view.explanation}")
    lines.append("")
    lines.append("按任意键返回。")
    y = 1
    for raw in lines:
        for chunk in textwrap.wrap(raw, max(10, w - 2)) or [""]:
            if y >= h - 1:
                break
            _safe(stdscr, y, 1, chunk, w - 2)
            y += 1
    stdscr.refresh()
    stdscr.getch()


def _draw_details(stdscr, session: TaskSession,
                  row: tuple[str, OperationView], top: int,
                  x: int, width: int, height: int) -> None:
    kind, view = row
    lines: list[str] = []
    if kind == "batch":
        lines.append(f"批量审查：{len(session.batch_views)} 项")
        lines.append("一次决定会同时处理这些中风险变更。")
        lines.append("")
        for item in session.batch_views:
            lines.append(f"- {item.operation.label} {item.operation.path}")
        lines.append("")
        lines.append("按 a 整批批准，按 r 整批拒绝。")
    else:
        lines.append(f"{view.operation.label}：{view.operation.path}")
        if view.operation.destination:
            lines.append(f"→ {view.operation.destination}")
        lines.append("")
        lines.append(f"风险：{view.risk.label} ({view.risk.score:.2f})")
        lines.append(f"可恢复：{'是' if view.risk.reversible else '否'}")
        lines.append("")
        lines.extend(f"• {r}" for r in view.risk.reasons)
        lines.append("")
        lines.append(view.explanation)
        lines.append("")
        lines.append("预览：")
        preview = session.workspace.preview(view.operation)
        lines.extend(preview.splitlines())

    y = top
    for raw in lines:
        if y >= top + height:
            break
        for chunk in textwrap.wrap(raw, max(10, width - 1)) or [""]:
            if y >= top + height:
                break
            _safe(stdscr, y, x, chunk, width - 1)
            y += 1


def _summary(stdscr, summary: dict) -> None:
    stdscr.erase()
    h, w = stdscr.getmaxyx()
    lines = [
        "任务完成",
        f"条件：{summary.get('condition', '')}",
        f"交互次数：{summary.get('interactions', 0)}",
        f"审查预算使用：{summary.get('reviews_used', 0)}/"
        f"{summary.get('budget', '-')}",
        f"用时：{summary.get('duration_s', 0):.1f}s",
        "",
        "按任意键继续。",
    ]
    y = max(1, h // 3)
    for line in lines:
        _safe(stdscr, y, max(1, (w - len(line)) // 2), line, w - 2)
        y += 1
    stdscr.refresh()
    stdscr.getch()


def _safe(stdscr, y: int, x: int, text: str, width: int,
          attr: int = 0) -> None:
    try:
        stdscr.addnstr(y, x, text, max(0, width), attr)
    except curses.error:
        pass


# ---------------------------------------------------------------- plain mode

def run_plain(session: TaskSession) -> dict:
    print("\n" + "=" * 72)
    print(f"ReviewBudget | {session.task.title} | {session.condition}")
    print(session.task.instructions)
    print(f"自动执行 {len(session.auto_views)} 项；待审 {session.pending_count} 项。")
    for view in session.auto_views:
        print(f"  [自动] {view.operation.label} {view.operation.path}")
    while True:
        if session.batch_views and not session.batch_done:
            print("\n批量审查：")
            for item in session.batch_views:
                print(f"  - {item.operation.label} {item.operation.path}")
            ans = _ask("整批批准? [y] 批准 / [n] 拒绝 / [d] 详情 / [u] 撤销 / [f] 完成: ")
            if ans == "y":
                session.approve_batch()
            elif ans == "n":
                session.reject_batch()
            elif ans == "d":
                for item in session.batch_views:
                    print(session.workspace.preview(item.operation))
            elif ans == "u":
                session.undo_last()
            elif ans == "f":
                if session.pending_count:
                    print(f"还有 {session.pending_count} 项待审。")
                else:
                    break
            continue

        pending = [v for v in session.individual_views if v.status == "pending"]
        if pending:
            view = pending[0]
            print(f"\n[{view.risk.label}风险] {view.operation.label} "
                  f"{view.operation.path}")
            print("  " + view.explanation)
            ans = _ask("[a] 批准 / [r] 拒绝 / [d] 详情 / [u] 撤销 / [f] 完成: ")
            if ans == "a":
                session.approve(view.id)
            elif ans == "r":
                session.reject(view.id)
            elif ans == "d":
                print(session.workspace.preview(view.operation))
            elif ans == "u":
                session.undo_last()
            elif ans == "f":
                summary = session.finish(force=True)
                print(f"已结束（{summary['pending_at_end']} 项未处理）。")
                return summary
            continue

        # Nothing pending. In auto_undo, the user may undo.
        ans = _ask("全部处理完毕。[u] 撤销最近一次 / [f] 完成: ")
        if ans == "u":
            view = session.undo_last()
            print(f"已撤销 {view.operation.path}" if view else "没有可撤销的操作")
        elif ans == "f":
            break
    summary = session.finish()
    print("\n完成：交互 "
          f"{summary['interactions']} 次，用时 {summary['duration_s']:.1f}s")
    return summary or {}


def _ask(prompt: str) -> str:
    try:
        return input(prompt).strip().lower()
    except EOFError:
        return "f"
