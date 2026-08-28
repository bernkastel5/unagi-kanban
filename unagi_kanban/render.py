"""Отрисовка: доска, список задач, детали, статистика.

- ANSI-цвета только если включены (флаг --no-color / автоопределение tty).
- Всё собирается в строки и возвращается — функциям рендера безразлично,
  куда идёт вывод (терминал, файл, JSON-режим не затронут).
"""

from datetime import date

from .repo import MAX_TASK_DEPTH, Status, Task

_ANSI = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "dim": "\033[2m",
    "red": "\033[31m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "blue": "\033[34m",
    "magenta": "\033[35m",
    "cyan": "\033[36m",
}


class Color:
    def __init__(self, enabled: bool):
        self.enabled = enabled

    def paint(self, text: str, *names: str) -> str:
        if not self.enabled or not names:
            return text
        codes = "".join(_ANSI[n] for n in names)
        return f"{codes}{text}{_ANSI['reset']}"


def _status_color(status: str) -> tuple[str, ...]:
    return {
        "todo": ("dim",),
        "in_progress": ("yellow",),
        "review": ("magenta",),
        "done": ("green",),
    }.get(status, ("blue",))


def _due_parts(t: Task, c: Color) -> list[str]:
    """Мета-строка задачи: срок (с подсветкой), метки, прогресс."""
    parts: list[str] = []
    if t.due_date:
        overdue = t.due_date < date.today().isoformat() and t.status != "done"
        soon = not overdue and (date.fromisoformat(t.due_date) - date.today()).days <= 3
        if overdue:
            parts.append(c.paint(f"⚑ {t.due_date} (просрочено)", "red", "bold"))
        elif soon:
            parts.append(c.paint(f"! {t.due_date}", "yellow"))
        else:
            parts.append(c.paint(t.due_date, "dim"))
    if t.priority == "high":
        parts.append(c.paint("▲ high", "red"))
    elif t.priority == "low":
        parts.append(c.paint("· low", "dim"))
    for label in t.labels:
        parts.append(c.paint(f"#{label}", "cyan"))
    if t.child_count:
        parts.append(c.paint(f"▸ подзадач: {t.child_count}", "blue"))
    if t.progress > 0 or t.child_count:
        parts.append(_progress_bar(t.progress, c))
    return parts


def _progress_bar(percent: int, c: Color, width: int = 10) -> str:
    filled = round(width * percent / 100)
    bar = "▓" * filled + "░" * (width - filled)
    color = "green" if percent >= 100 else "cyan"
    return c.paint(f"{bar} {percent}%", color)


def _wrap(text: str, width: int) -> list[str]:
    lines = []
    while len(text) > width:
        cut = text.rfind(" ", 0, width)
        if cut <= 0:
            cut = width
        lines.append(text[:cut])
        text = text[cut:].strip()
    lines.append(text)
    return lines


def render_board(board_data: list[dict], c: Color, terminal_width: int = 100) -> str:
    """Доска: колонки рядом (если влезают), иначе — столбиком."""
    out: list[str] = []
    for proj_block in board_data:
        proj = proj_block["project"]
        columns = proj_block["columns"]
        out.append(c.paint(f"≡ {proj.name}  ({proj.slug})", "bold", "blue"))
        if proj.description:
            out.append(c.paint(f"  {proj.description}", "dim"))

        blocks = [_render_column(col, c) for col in columns]
        col_width = max((len(b["lines"][0]) if b["lines"] else 0) for b in blocks)
        col_width = min(max(col_width + 4, 12), 36)
        if len(blocks) * (col_width + 2) <= terminal_width:
            # колонки рядом
            heights = [len(b["lines"]) for b in blocks]
            max_h = max(heights) if heights else 0
            for i in range(max_h):
                row = []
                for b, h in zip(blocks, heights):
                    line = b["lines"][i] if i < h else ""
                    row.append(line.ljust(col_width))
                out.append("  " + "   ".join(row).rstrip())
        else:
            # столбиком
            for b in blocks:
                out.extend("  " + line for line in b["lines"])
                out.append("")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def _render_column(col: dict, c: Color) -> dict:
    st: Status = col["status"]
    tasks: list[Task] = col["tasks"]
    header = c.paint(f"─ {st.label} [{len(tasks)}] ", "bold") + c.paint("─" * 20, "dim")
    lines = [header]
    for t in tasks:
        branch = "↳ " if t.parent_id is not None else ""
        lines.append(c.paint(f"#{t.id} ", "cyan") + branch + c.paint(t.title, "bold"))
        parts = _due_parts(t, c)
        if parts:
            lines.append("    " + " · ".join(parts))
    return {"lines": lines}


def render_tasks(tasks: list[Task], c: Color) -> str:
    if not tasks:
        return c.paint("Задач не найдено.\n", "dim")
    out = []
    for t in tasks:
        status_part = c.paint(f"[{t.status}]", *_status_color(t.status))
        parts = _due_parts(t, c)
        meta = "  " + " · ".join(parts) if parts else ""
        relation = f"↳ #{t.parent_id} " if t.parent_id is not None else ""
        out.append(
            f"{c.paint(f'#{t.id:<4}', 'cyan')} {status_part:<14} {relation}{t.title}{meta}"
        )
    return "\n".join(out) + "\n"


def render_task_tree(tree_data: list[dict], c: Color) -> str:
    """Древовидный список. Графический UI использует те же данные для раскрытия."""
    if not tree_data:
        return c.paint("Задач не найдено.\n", "dim")
    lines: list[str] = []

    def visit(node: dict, prefix: str, is_last: bool) -> None:
        task: Task = node["task"]
        branch = "└─ " if is_last else "├─ "
        status = c.paint(f"[{task.status}]", *_status_color(task.status))
        derived = " · авто" if task.child_count else ""
        lines.append(
            f"{prefix}{branch}{c.paint(f'#{task.id}', 'cyan')} {status} "
            f"{task.title} · {task.progress}%{derived}"
        )
        children = node["children"]
        child_prefix = prefix + ("   " if is_last else "│  ")
        for index, child in enumerate(children):
            visit(child, child_prefix, index == len(children) - 1)

    for index, root in enumerate(tree_data):
        visit(root, "", index == len(tree_data) - 1)
    return "\n".join(lines) + "\n"


def render_task_detail(t: Task, c: Color) -> str:
    lines = [
        c.paint(f"#{t.id} {t.title}", "bold"),
        f"  проект:     {t.project_slug}",
        f"  статус:     {c.paint(f'[{t.status}]', *_status_color(t.status))} {t.status_label}",
        f"  родитель:   {'#' + str(t.parent_id) if t.parent_id is not None else '—'}",
        f"  уровень:    {t.depth}/{MAX_TASK_DEPTH}",
        f"  подзадачи:  {t.child_count}",
        f"  приоритет:  {t.priority}",
        f"  прогресс:   {_progress_bar(t.progress, c)}"
        + (" (автоматически по подзадачам)" if t.child_count else ""),
        f"  срок:       {t.due_date or '—'}",
        f"  метки:      {', '.join('#' + l for l in t.labels) or '—'}",
        f"  создана:    {t.created_at}",
        f"  изменена:   {t.updated_at}",
    ]
    if t.description:
        lines.append("  описание:")
        lines.extend(f"    {line}" for line in t.description.splitlines())
    return "\n".join(lines) + "\n"


def render_stats(stats_data: list[dict], c: Color) -> str:
    if not stats_data:
        return c.paint("Проектов нет. Создайте первый: kanban projects new <имя>\n", "dim")
    out = [c.paint("Сводка по проектам", "bold")]
    for s in stats_data:
        parts = [
            f"задач: {s['total']}",
            c.paint(f"готово: {s['done']} ({s['done_percent']}%)", "green"),
            f"средн. прогресс: {s['avg_progress']}%",
        ]
        if s["overdue"]:
            parts.append(c.paint(f"просрочено: {s['overdue']}", "red"))
        statuses = "  ".join(f"{k}: {v}" for k, v in sorted(s["by_status"].items()))
        out.append(f"{c.paint(s['slug'], 'bold', 'blue')}: " + " | ".join(parts))
        out.append(f"    {c.paint(statuses, 'dim')}")
    return "\n".join(out) + "\n"
