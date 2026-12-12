"""Слой данных (репозиторий): все операции с БД.

Принципы:
- каждая функция принимает путь к БД явно (db_path) — никакого скрытого
  состояния, легко тестировать и переносить на серверный движок;
- ошибки — явные KanbanError с конкретным сообщением, никаких тихих
  проглатываний;
- границы валидируются здесь (poka-yoke): приоритет, прогресс 0..100,
  дата ISO, дубликаты, принадлежность статуса проекту.
"""

import math
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime

from . import db

PRIORITIES = ("low", "medium", "high")
MAX_TASK_DEPTH = 5
DEFAULT_STATUSES = (
    ("todo", "To do"),
    ("in_progress", "В работе"),
    ("review", "Ревью"),
    ("done", "Готово"),
)


class KanbanError(Exception):
    """Ошибка предметной области: печатается пользователю как «Ошибка: …»."""


@dataclass
class Project:
    id: int
    slug: str
    name: str
    description: str
    created_at: str


@dataclass
class Status:
    id: int
    project_id: int
    name: str
    label: str
    position: int


@dataclass
class Task:
    id: int
    project_id: int
    project_slug: str
    title: str
    description: str
    status: str            # машинное имя статуса
    status_label: str
    priority: str
    progress: int
    due_date: str | None
    parent_id: int | None
    position: int
    created_at: str
    updated_at: str
    depth: int = 1
    child_count: int = 0
    labels: list[str] = field(default_factory=list)


@dataclass
class Checkpoint:
    id: int
    project_slug: str
    title: str
    description: str
    owner: str
    effort: float
    crossed: bool
    position: int
    x: float
    y: float
    created_at: str
    updated_at: str


FLOW_STATES = ("running", "waiting", "stopped")


def _checkpoint_from_row(row) -> Checkpoint:
    return Checkpoint(
        id=row["id"], project_slug=row["project_slug"], title=row["title"],
        description=row["description"], owner=row["owner"],
        effort=float(row["effort"]), crossed=bool(row["crossed"]),
        position=row["position"], x=float(row["x"]), y=float(row["y"]),
        created_at=row["created_at"], updated_at=row["updated_at"],
    )


# --------------------------------------------------------------------------
# Вспомогательное
# --------------------------------------------------------------------------

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _validate_priority(value: str) -> str:
    if value not in PRIORITIES:
        raise KanbanError(f"Приоритет должен быть одним из: {', '.join(PRIORITIES)} (получено: {value!r})")
    return value


def _validate_progress(value: int) -> int:
    value = int(value)
    if not 0 <= value <= 100:
        raise KanbanError(f"Прогресс должен быть в диапазоне 0..100 (получено: {value})")
    return value


def _validate_due(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    try:
        date.fromisoformat(value)
    except ValueError:
        raise KanbanError(f"Дата должна быть в формате ГГГГ-ММ-ДД (получено: {value!r})")
    return value


_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _slugify(name: str) -> str:
    lowered = name.lower()
    for cyr, lat in _TRANSLIT.items():
        lowered = lowered.replace(cyr, lat)
    slug = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    return slug or "proj"


def _unique_slug(conn, base: str) -> str:
    slug = base
    n = 2
    while conn.execute("SELECT 1 FROM projects WHERE slug = ?", (slug,)).fetchone():
        slug = f"{base}-{n}"
        n += 1
    return slug


def _require_project(conn, slug: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
    if row is not None:
        return row
    # Нечёткое сопоставление: если подстрока однозначно указывает на один проект —
    # принимаем (удобно агентам и при опечатках), иначе — явная ошибка со списком.
    # Сопоставление в Python: SQLite lower()/LIKE не работают с кириллицей.
    needle = slug.lower()
    rows = [r for r in conn.execute("SELECT * FROM projects").fetchall()
            if needle in r["slug"].lower() or needle in r["name"].lower()]
    if len(rows) == 1:
        return rows[0]
    if len(rows) > 1:
        names = ", ".join(f"{r['slug']!r}" for r in rows)
        raise KanbanError(
            f"Запись {slug!r} неоднозначна: подходят несколько проектов ({names}). Уточните slug."
        )
    raise KanbanError(f"Проект с именем {slug!r} не найден. Список: «kanban projects ls»")


def _require_task(conn, task_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise KanbanError(f"Задача #{task_id} не найдена. Список: «kanban tasks»")
    return row


def _require_status(conn, project_id: int, status_name: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM statuses WHERE project_id = ? AND name = ?",
        (project_id, status_name),
    ).fetchone()
    if row is None:
        raise KanbanError(
            f"Статус {status_name!r} не найден в этом проекте. Список: «kanban statuses ls»"
        )
    return row


def _task_labels(conn, task_id: int) -> list[str]:
    rows = conn.execute(
        """SELECT l.name FROM labels l
           JOIN task_labels tl ON tl.label_id = l.id
           WHERE tl.task_id = ? ORDER BY l.name""",
        (task_id,),
    ).fetchall()
    return [r["name"] for r in rows]


def _normalize_positions(conn, status_id: int) -> None:
    """Перенумеровывает position задач в статусе 0..n-1 по текущему порядку id."""
    rows = conn.execute(
        "SELECT id FROM tasks WHERE status_id = ? ORDER BY position, id",
        (status_id,),
    ).fetchall()
    for i, row in enumerate(rows):
        conn.execute("UPDATE tasks SET position = ? WHERE id = ?", (i, row["id"]))


def _task_depth(conn, task_id: int) -> int:
    """Уровень задачи: корневая — 1. Заодно защищается от повреждённых циклов."""
    depth = 1
    seen = {task_id}
    row = _require_task(conn, task_id)
    parent_id = row["parent_id"]
    while parent_id is not None:
        if parent_id in seen:
            raise KanbanError(f"В иерархии задачи #{task_id} обнаружен цикл")
        seen.add(parent_id)
        parent = _require_task(conn, parent_id)
        depth += 1
        parent_id = parent["parent_id"]
    return depth


def _subtree_height(conn, task_id: int) -> int:
    """Высота поддерева, считая саму задачу уровнем 1."""
    row = conn.execute(
        """WITH RECURSIVE descendants(id, level) AS (
               SELECT id, 1 FROM tasks WHERE id = ?
               UNION ALL
               SELECT t.id, descendants.level + 1
               FROM tasks t JOIN descendants ON t.parent_id = descendants.id
           )
           SELECT COALESCE(MAX(level), 1) AS height FROM descendants""",
        (task_id,),
    ).fetchone()
    return int(row["height"])


def _validate_parent(conn, task: sqlite3.Row, parent_id: int | None) -> None:
    """Проверяет проект, отсутствие цикла и предел глубины перед привязкой."""
    if parent_id is None:
        return
    if parent_id == task["id"]:
        raise KanbanError("Задача не может быть подзадачей самой себя")
    parent = _require_task(conn, parent_id)
    if parent["project_id"] != task["project_id"]:
        raise KanbanError("Родитель и подзадача должны находиться в одном проекте")

    ancestor_id: int | None = parent_id
    seen: set[int] = set()
    while ancestor_id is not None:
        if ancestor_id == task["id"]:
            raise KanbanError("Нельзя сделать задачу подзадачей собственного потомка")
        if ancestor_id in seen:
            raise KanbanError("В иерархии задач обнаружен цикл")
        seen.add(ancestor_id)
        ancestor = _require_task(conn, ancestor_id)
        ancestor_id = ancestor["parent_id"]

    new_depth = _task_depth(conn, parent_id) + 1
    deepest = new_depth + _subtree_height(conn, task["id"]) - 1
    if deepest > MAX_TASK_DEPTH:
        raise KanbanError(
            f"Максимальная глубина — {MAX_TASK_DEPTH} уровней (корневая задача — уровень 1)"
        )


def _recalculate_ancestors(conn, first_parent_id: int | None) -> None:
    """Поднимает средний прогресс непосредственных детей до самого корня."""
    task_id = first_parent_id
    seen: set[int] = set()
    now = _now()
    while task_id is not None:
        if task_id in seen:
            raise KanbanError("В иерархии задач обнаружен цикл")
        seen.add(task_id)
        row = _require_task(conn, task_id)
        children = conn.execute(
            "SELECT progress FROM tasks WHERE parent_id = ? ORDER BY id", (task_id,)
        ).fetchall()
        if children:
            progress = int(sum(child["progress"] for child in children) / len(children) + 0.5)
            conn.execute(
                "UPDATE tasks SET progress = ?, updated_at = ? WHERE id = ?",
                (progress, now, task_id),
            )
        task_id = row["parent_id"]


# --------------------------------------------------------------------------
# Проекты
# --------------------------------------------------------------------------

def create_project(db_path, name: str, slug: str | None = None, description: str = "") -> Project:
    if not isinstance(name, str) or not name.strip():
        raise KanbanError("Название проекта не может быть пустым")
    name = name.strip()
    conn = db.connect(db_path)
    try:
        if slug is None:
            slug = _unique_slug(conn, _slugify(name))
        else:
            slug = _slugify(slug)
            if conn.execute("SELECT 1 FROM projects WHERE slug = ?", (slug,)).fetchone():
                raise KanbanError(f"Проект с именем {slug!r} уже существует")
        cur = conn.execute(
            "INSERT INTO projects (slug, name, description, created_at) VALUES (?, ?, ?, ?)",
            (slug, name, description.strip(), _now()),
        )
        project_id = cur.lastrowid
        conn.execute(
            "INSERT INTO project_flow (project_id, status, updated_at) VALUES (?, 'stopped', ?)",
            (project_id, _now()),
        )
        for pos, (sname, slabel) in enumerate(DEFAULT_STATUSES):
            conn.execute(
                "INSERT INTO statuses (project_id, name, label, position) VALUES (?, ?, ?, ?)",
                (project_id, sname, slabel, pos),
            )
        conn.commit()
        return get_project(db_path, slug)
    finally:
        conn.close()


def list_projects(db_path) -> list[Project]:
    conn = db.connect(db_path)
    try:
        rows = conn.execute("SELECT * FROM projects ORDER BY name").fetchall()
        return [Project(**{k: r[k] for k in Project.__dataclass_fields__}) for r in rows]
    finally:
        conn.close()


def get_project(db_path, slug: str) -> Project:
    conn = db.connect(db_path)
    try:
        row = _require_project(conn, slug)
        return Project(**{k: row[k] for k in Project.__dataclass_fields__})
    finally:
        conn.close()


def update_project(
    db_path,
    current_slug: str,
    name: str | None = None,
    slug: str | None = None,
    description: str | None = None,
) -> Project:
    """Изменяет название, slug и/или описание существующего проекта."""
    conn = db.connect(db_path)
    try:
        row = _require_project(conn, current_slug)
        changes: list[str] = []
        params: list[str] = []
        resulting_slug = row["slug"]

        if name is not None:
            if not isinstance(name, str) or not name.strip():
                raise KanbanError("Название проекта не может быть пустым")
            changes.append("name = ?")
            params.append(name.strip())
        if slug is not None:
            if not isinstance(slug, str) or not slug.strip():
                raise KanbanError("Slug проекта не может быть пустым")
            resulting_slug = _slugify(slug)
            duplicate = conn.execute(
                "SELECT 1 FROM projects WHERE slug = ? AND id != ?",
                (resulting_slug, row["id"]),
            ).fetchone()
            if duplicate:
                raise KanbanError(f"Проект с именем {resulting_slug!r} уже существует")
            changes.append("slug = ?")
            params.append(resulting_slug)
        if description is not None:
            if not isinstance(description, str):
                raise KanbanError("Описание проекта должно быть текстом")
            changes.append("description = ?")
            params.append(description.strip())

        if changes:
            conn.execute(
                f"UPDATE projects SET {', '.join(changes)} WHERE id = ?",
                params + [row["id"]],
            )
            conn.commit()
        return get_project(db_path, resulting_slug)
    finally:
        conn.close()


def delete_project(db_path, slug: str, force: bool = False) -> None:
    """Удаление проекта каскадно снимает статусы, задачи и метки.

    Разрушающая операция — требует явного --force (андон: разрушение
    данных только по явному разрешению).
    """
    if not force:
        raise KanbanError(
            f"Удаление проекта {slug!r} необратимо (все задачи будут удалены). "
            "Подтвердите: kanban projects rm <slug> --force"
        )
    conn = db.connect(db_path)
    try:
        row = _require_project(conn, slug)
        conn.execute("DELETE FROM projects WHERE id = ?", (row["id"],))
        conn.commit()
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Статусы (колонки)
# --------------------------------------------------------------------------

def list_statuses(db_path, project_slug: str) -> list[Status]:
    conn = db.connect(db_path)
    try:
        proj = _require_project(conn, project_slug)
        rows = conn.execute(
            "SELECT * FROM statuses WHERE project_id = ? ORDER BY position", (proj["id"],)
        ).fetchall()
        return [Status(**{k: r[k] for k in Status.__dataclass_fields__}) for r in rows]
    finally:
        conn.close()


def add_status(db_path, project_slug: str, name: str, label: str | None = None) -> Status:
    conn = db.connect(db_path)
    try:
        proj = _require_project(conn, project_slug)
        name = name.strip()
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
            raise KanbanError(
                "Машинное имя статуса: строчные латинские буквы, цифры, "
                "_ и -; первый символ — буква"
            )
        if conn.execute(
            "SELECT 1 FROM statuses WHERE project_id = ? AND name = ?", (proj["id"], name)
        ).fetchone():
            raise KanbanError(f"Статус {name!r} уже есть в проекте {project_slug!r}")
        cur = conn.execute(
            "INSERT INTO statuses (project_id, name, label, position) VALUES (?, ?, ?, "
            "(SELECT COALESCE(MAX(position), -1) + 1 FROM statuses WHERE project_id = ?))",
            (proj["id"], name, label.strip() if label else name, proj["id"]),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM statuses WHERE id = ?", (cur.lastrowid,)).fetchone()
        return Status(**{k: row[k] for k in Status.__dataclass_fields__})
    finally:
        conn.close()


def rename_status(db_path, project_slug: str, name: str, label: str) -> Status:
    label = label.strip()
    if not label:
        raise KanbanError("Отображаемая подпись статуса не может быть пустой")
    conn = db.connect(db_path)
    try:
        proj = _require_project(conn, project_slug)
        row = _require_status(conn, proj["id"], name)
        conn.execute("UPDATE statuses SET label = ? WHERE id = ?", (label, row["id"]))
        conn.commit()
        updated = conn.execute("SELECT * FROM statuses WHERE id = ?", (row["id"],)).fetchone()
        return Status(**{k: updated[k] for k in Status.__dataclass_fields__})
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Задачи
# --------------------------------------------------------------------------

def create_task(
    db_path,
    project_slug: str,
    title: str,
    status: str = "todo",
    description: str = "",
    priority: str = "medium",
    progress: int = 0,
    due_date: str | None = None,
    labels: list[str] | None = None,
    parent_id: int | None = None,
) -> Task:
    title = title.strip()
    if not title:
        raise KanbanError("Название задачи не может быть пустым")
    priority = _validate_priority(priority)
    progress = _validate_progress(progress)
    due_date = _validate_due(due_date)

    conn = db.connect(db_path)
    try:
        proj = _require_project(conn, project_slug)
        st = _require_status(conn, proj["id"], status)
        if parent_id is not None:
            parent = _require_task(conn, parent_id)
            if parent["project_id"] != proj["id"]:
                raise KanbanError("Родитель и подзадача должны находиться в одном проекте")
            if _task_depth(conn, parent_id) >= MAX_TASK_DEPTH:
                raise KanbanError(
                    f"Максимальная глубина — {MAX_TASK_DEPTH} уровней "
                    "(корневая задача — уровень 1)"
                )
        cur = conn.execute(
            """INSERT INTO tasks (project_id, status_id, title, description, priority,
                                  progress, due_date, parent_id, position, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, (SELECT COALESCE(MAX(position), -1) + 1
                                               FROM tasks WHERE status_id = ?), ?, ?)""",
            (proj["id"], st["id"], title, description.strip(), priority,
             progress, due_date, parent_id, st["id"], _now(), _now()),
        )
        task_id = cur.lastrowid
        for label in labels or []:
            _add_label(conn, task_id, proj["id"], label)
        _recalculate_ancestors(conn, parent_id)
        conn.commit()
        return get_task(db_path, task_id)
    finally:
        conn.close()


def _add_label(conn, task_id: int, project_id: int, name: str) -> None:
    name = name.strip()
    if not name:
        return
    row = conn.execute(
        "SELECT id FROM labels WHERE project_id = ? AND name = ?", (project_id, name)
    ).fetchone()
    if row is None:
        cur = conn.execute("INSERT INTO labels (project_id, name) VALUES (?, ?)", (project_id, name))
        label_id = cur.lastrowid
    else:
        label_id = row["id"]
    conn.execute(
        "INSERT OR IGNORE INTO task_labels (task_id, label_id) VALUES (?, ?)", (task_id, label_id)
    )


def _remove_label(conn, task_id: int, name: str) -> None:
    conn.execute(
        """DELETE FROM task_labels WHERE task_id = ? AND label_id IN
           (SELECT id FROM labels WHERE name = ?)""",
        (task_id, name.strip()),
    )


def get_task(db_path, task_id: int) -> Task:
    conn = db.connect(db_path)
    try:
        row = _require_task(conn, task_id)
        proj = conn.execute("SELECT slug FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
        st = conn.execute("SELECT * FROM statuses WHERE id = ?", (row["status_id"],)).fetchone()
        return Task(
            id=row["id"],
            project_id=row["project_id"],
            project_slug=proj["slug"],
            title=row["title"],
            description=row["description"],
            status=st["name"],
            status_label=st["label"],
            priority=row["priority"],
            progress=row["progress"],
            due_date=row["due_date"],
            parent_id=row["parent_id"],
            position=row["position"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            depth=_task_depth(conn, row["id"]),
            child_count=conn.execute(
                "SELECT COUNT(*) AS count FROM tasks WHERE parent_id = ?", (row["id"],)
            ).fetchone()["count"],
            labels=_task_labels(conn, row["id"]),
        )
    finally:
        conn.close()


def update_task(
    db_path,
    task_id: int,
    title: str | None = None,
    description: str | None = None,
    status: str | None = None,
    priority: str | None = None,
    progress: int | None = None,
    due_date: str | None = None,
    clear_due: bool = False,
    labels_add: list[str] | None = None,
    labels_remove: list[str] | None = None,
    parent_id: int | None = None,
    change_parent: bool = False,
) -> Task:
    conn = db.connect(db_path)
    try:
        row = _require_task(conn, task_id)
        old_parent_id = row["parent_id"]
        changes: list[str] = []
        params: list = []

        if change_parent:
            _validate_parent(conn, row, parent_id)
            changes.append("parent_id = ?")
            params.append(parent_id)

        if title is not None:
            title = title.strip()
            if not title:
                raise KanbanError("Название задачи не может быть пустым")
            changes.append("title = ?")
            params.append(title)
        if description is not None:
            changes.append("description = ?")
            params.append(description.strip())
        if priority is not None:
            changes.append("priority = ?")
            params.append(_validate_priority(priority))
        if progress is not None:
            child_count = conn.execute(
                "SELECT COUNT(*) AS count FROM tasks WHERE parent_id = ?", (task_id,)
            ).fetchone()["count"]
            if child_count:
                raise KanbanError(
                    "Прогресс родительской задачи вычисляется автоматически "
                    "как среднее прогресса её непосредственных подзадач"
                )
            changes.append("progress = ?")
            params.append(_validate_progress(progress))
        if status is not None:
            proj = conn.execute("SELECT * FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
            st = _require_status(conn, proj["id"], status)
            if st["id"] != row["status_id"]:
                changes.append("status_id = ?")
                params.append(st["id"])
                # переносим в конец новой колонки
                changes.append("position = (SELECT COALESCE(MAX(position), -1) + 1 FROM tasks WHERE status_id = ?)")
                params.append(st["id"])
        if due_date is not None:
            changes.append("due_date = ?")
            params.append(_validate_due(due_date))
        if clear_due:
            changes.append("due_date = NULL")

        if changes:
            params.append(_now())
            changes.append("updated_at = ?")
            conn.execute(f"UPDATE tasks SET {', '.join(changes)} WHERE id = ?", params + [task_id])

        for label in labels_add or []:
            _add_label(conn, task_id, row["project_id"], label)
        for label in labels_remove or []:
            _remove_label(conn, task_id, label)

        if progress is not None:
            _recalculate_ancestors(conn, parent_id if change_parent else old_parent_id)
        if change_parent:
            _recalculate_ancestors(conn, old_parent_id)
            if parent_id != old_parent_id:
                _recalculate_ancestors(conn, parent_id)

        conn.commit()
        return get_task(db_path, task_id)
    finally:
        conn.close()


def move_task(db_path, task_id: int, status: str) -> Task:
    """Перенос задачи в статус (в конец колонки)."""
    return update_task(db_path, task_id, status=status)


def mark_done(db_path, task_id: int) -> Task:
    task = get_task(db_path, task_id)
    if task.child_count:
        # Статус независим, а прогресс родителя остаётся производным от детей.
        return update_task(db_path, task_id, status="done")
    return update_task(db_path, task_id, status="done", progress=100)


def set_task_parent(db_path, task_id: int, parent_id: int | None) -> Task:
    """Привязывает задачу к родителю или делает корневой (parent_id=None)."""
    return update_task(db_path, task_id, parent_id=parent_id, change_parent=True)


def reorder_task(db_path, task_id: int, direction: str) -> None:
    """direction: up | down | top | bottom — внутри текущей колонки."""
    if direction not in ("up", "down", "top", "bottom"):
        raise KanbanError("Направление: up | down | top | bottom")
    conn = db.connect(db_path)
    try:
        row = _require_task(conn, task_id)
        ids = [
            r["id"]
            for r in conn.execute(
                "SELECT id FROM tasks WHERE status_id = ? ORDER BY position, id",
                (row["status_id"],),
            ).fetchall()
        ]
        idx = ids.index(task_id)
        if direction == "up" and idx > 0:
            ids[idx], ids[idx - 1] = ids[idx - 1], ids[idx]
        elif direction == "down" and idx < len(ids) - 1:
            ids[idx], ids[idx + 1] = ids[idx + 1], ids[idx]
        elif direction == "top":
            ids.insert(0, ids.pop(idx))
        elif direction == "bottom":
            ids.append(ids.pop(idx))
        for i, tid in enumerate(ids):
            conn.execute("UPDATE tasks SET position = ? WHERE id = ?", (i, tid))
        conn.commit()
    finally:
        conn.close()


def delete_task(db_path, task_id: int) -> None:
    conn = db.connect(db_path)
    try:
        row = _require_task(conn, task_id)
        parent_id = row["parent_id"]
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        _recalculate_ancestors(conn, parent_id)
        conn.commit()
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Выборки
# --------------------------------------------------------------------------

def list_tasks(
    db_path,
    project_slug: str | None = None,
    status: str | None = None,
    label: str | list[str] | None = None,
    search: str | None = None,
    has_due: bool = False,
    overdue_only: bool = False,
) -> list[Task]:
    conn = db.connect(db_path)
    try:
        sql = """SELECT t.* FROM tasks t
                 JOIN statuses s ON s.id = t.status_id
                 JOIN projects p ON p.id = t.project_id"""
        where: list[str] = []
        params: list = []

        if project_slug is not None:
            project = _require_project(conn, project_slug)
            where.append("p.id = ?")
            params.append(project["id"])
        if status is not None:
            where.append("s.name = ?")
            params.append(status)
        if label:
            requested_labels = [label] if isinstance(label, str) else label
            for requested_label in requested_labels:
                where.append(
                    "EXISTS (SELECT 1 FROM task_labels tl "
                    "JOIN labels l ON l.id = tl.label_id "
                    "WHERE tl.task_id = t.id AND l.name = ?)"
                )
                params.append(requested_label)
        if search:
            where.append("(t.title LIKE ? OR t.description LIKE ?)")
            params.extend([f"%{search}%", f"%{search}%"])
        if has_due:
            where.append("t.due_date IS NOT NULL")
        if overdue_only:
            where.append("t.due_date IS NOT NULL AND t.due_date < ? AND s.name != 'done'")
            params.append(date.today().isoformat())

        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY p.name, s.position, t.position, t.id"
        rows = conn.execute(sql, params).fetchall()
        return [get_task(db_path, r["id"]) for r in rows]
    finally:
        conn.close()


def task_tree_data(
    db_path, project_slug: str | None = None, root_id: int | None = None
) -> list[dict]:
    """Иерархия задач для терминала, JSON-протокола и графического UI."""
    if root_id is not None:
        root = get_task(db_path, root_id)
        if project_slug is not None:
            project = get_project(db_path, project_slug)
            if root.project_id != project.id:
                raise KanbanError(f"Задача #{root_id} не принадлежит проекту {project.slug!r}")
        tasks = list_tasks(db_path, project_slug=root.project_slug)
    else:
        tasks = list_tasks(db_path, project_slug=project_slug)

    children: dict[int | None, list[Task]] = {}
    for task in tasks:
        children.setdefault(task.parent_id, []).append(task)

    def build(task: Task, path: set[int]) -> dict:
        if task.id in path:
            raise KanbanError(f"В иерархии задачи #{task.id} обнаружен цикл")
        next_path = path | {task.id}
        return {
            "task": task,
            "children": [build(child, next_path) for child in children.get(task.id, [])],
        }

    if root_id is not None:
        roots = [next(task for task in tasks if task.id == root_id)]
    else:
        roots = children.get(None, [])
    return [build(task, set()) for task in roots]


def board_data(db_path, project_slug: str | None = None) -> list[dict]:
    """Данные доски: проекты с колонками и задачами.

    Формат (стабилен для JSON-протокола):
    [{"project": Project, "columns": [{"status": Status, "tasks": [Task, ...]}, ...]}, ...]
    """
    projects = [get_project(db_path, project_slug)] if project_slug else list_projects(db_path)
    result = []
    for proj in projects:
        columns = []
        for st in list_statuses(db_path, proj.slug):
            tasks = [t for t in list_tasks(db_path, project_slug=proj.slug) if t.status == st.name]
            columns.append({"status": st, "tasks": tasks})
        result.append({"project": proj, "columns": columns})
    return result


def stats(db_path) -> list[dict]:
    """Сводка по всем проектам: задачи, по статусам, готово, просрочено, средний прогресс."""
    result = []
    today = date.today().isoformat()
    for proj in list_projects(db_path):
        tasks = list_tasks(db_path, project_slug=proj.slug)
        by_status: dict[str, int] = {}
        for t in tasks:
            by_status[t.status] = by_status.get(t.status, 0) + 1
        done = by_status.get("done", 0)
        overdue = sum(
            1 for t in tasks
            if t.due_date and t.due_date < today and t.status != "done"
        )
        avg_progress = round(sum(t.progress for t in tasks) / len(tasks)) if tasks else 0
        result.append({
            "slug": proj.slug,
            "name": proj.name,
            "total": len(tasks),
            "by_status": by_status,
            "done": done,
            "done_percent": round(100 * done / len(tasks)) if tasks else 0,
            "overdue": overdue,
            "avg_progress": avg_progress,
        })
    return result


def set_flow_status(db_path, project_slug: str, status: str) -> dict:
    """Устанавливает светофор проекта: running, waiting или stopped."""
    if status not in FLOW_STATES:
        raise KanbanError(f"Состояние проекта должно быть одним из: {', '.join(FLOW_STATES)}")
    conn = db.connect(db_path)
    try:
        project = _require_project(conn, project_slug)
        now = _now()
        conn.execute(
            "INSERT INTO project_flow(project_id,status,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(project_id) DO UPDATE SET status=excluded.status,updated_at=excluded.updated_at",
            (project["id"], status, now),
        )
        conn.commit()
        return {"project_slug": project["slug"], "status": status, "updated_at": now}
    finally:
        conn.close()


def list_flow(db_path) -> list[dict]:
    """Возвращает статус и последовательность контрольных точек всех проектов."""
    conn = db.connect(db_path)
    try:
        projects = conn.execute(
            "SELECT p.id,p.slug,p.name,p.description,COALESCE(f.status,'stopped') AS status, "
            "COALESCE(f.updated_at,p.created_at) AS updated_at "
            "FROM projects p LEFT JOIN project_flow f ON f.project_id=p.id ORDER BY p.name"
        ).fetchall()
        result = []
        for project in projects:
            rows = conn.execute(
                "SELECT c.*,p.slug AS project_slug FROM checkpoints c "
                "JOIN projects p ON p.id=c.project_id WHERE c.project_id=? "
                "ORDER BY c.position,c.id", (project["id"],)
            ).fetchall()
            links = conn.execute(
                "SELECT l.from_id,l.to_id FROM checkpoint_links l "
                "JOIN checkpoints a ON a.id=l.from_id JOIN checkpoints b ON b.id=l.to_id "
                "WHERE a.project_id=? AND b.project_id=? ORDER BY l.from_id,l.to_id",
                (project["id"], project["id"]),
            ).fetchall()
            result.append({
                "slug": project["slug"], "name": project["name"],
                "description": project["description"], "status": project["status"],
                "updated_at": project["updated_at"],
                "checkpoints": [_checkpoint_from_row(row).__dict__ for row in rows],
                "links": [{"from_id": row["from_id"], "to_id": row["to_id"]} for row in links],
            })
        return result
    finally:
        conn.close()


def _validate_checkpoint_coordinate(value, axis: str) -> float:
    try:
        coordinate = float(value)
    except (TypeError, ValueError):
        raise KanbanError(f"Координата {axis} должна быть числом")
    limit = 1000 if axis == "x" else 450
    if not math.isfinite(coordinate) or not 0 <= coordinate <= limit:
        raise KanbanError(f"Координата {axis} должна быть в диапазоне 0..{limit}")
    return coordinate


def create_checkpoint(
    db_path, project_slug: str, title: str, description: str = "",
    owner: str = "", effort: float = 0, x: float | None = None,
    y: float | None = None,
) -> Checkpoint:
    if not isinstance(title, str) or not title.strip():
        raise KanbanError("Название контрольной точки не может быть пустым")
    try:
        effort = float(effort)
    except (TypeError, ValueError):
        raise KanbanError("Оценка усилий должна быть неотрицательным числом человеко-дней")
    if not 0 <= effort <= 10000:
        raise KanbanError("Оценка усилий должна быть в диапазоне 0..10000 человеко-дней")
    conn = db.connect(db_path)
    try:
        project = _require_project(conn, project_slug)
        position = conn.execute(
            "SELECT COALESCE(MAX(position),-1)+1 FROM checkpoints WHERE project_id=?",
            (project["id"],),
        ).fetchone()[0]
        point_x = _validate_checkpoint_coordinate(
            x if x is not None else 130 + (position % 4) * 245, "x"
        )
        point_y = _validate_checkpoint_coordinate(
            y if y is not None else 75 + ((position // 4) % 3) * 140, "y"
        )
        now = _now()
        cur = conn.execute(
            "INSERT INTO checkpoints(project_id,title,description,owner,effort,crossed,position,x,y,created_at,updated_at) "
            "VALUES(?,?,?,?,?,0,?,?,?,?,?)",
            (project["id"], title.strip(), str(description or "").strip(),
             str(owner or "").strip(), effort, position, point_x, point_y, now, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT c.*,p.slug AS project_slug FROM checkpoints c JOIN projects p ON p.id=c.project_id WHERE c.id=?",
            (cur.lastrowid,),
        ).fetchone()
        return _checkpoint_from_row(row)
    finally:
        conn.close()


def update_checkpoint(
    db_path, checkpoint_id: int, *, title=None, description=None, owner=None,
    effort=None, crossed=None, x=None, y=None,
) -> Checkpoint:
    conn = db.connect(db_path)
    try:
        row = conn.execute("SELECT * FROM checkpoints WHERE id=?", (checkpoint_id,)).fetchone()
        if row is None:
            raise KanbanError(f"Контрольная точка #{checkpoint_id} не найдена")
        new_title = row["title"] if title is None else str(title).strip()
        if not new_title:
            raise KanbanError("Название контрольной точки не может быть пустым")
        new_effort = row["effort"] if effort is None else float(effort)
        if not 0 <= new_effort <= 10000:
            raise KanbanError("Оценка усилий должна быть в диапазоне 0..10000 человеко-дней")
        new_crossed = row["crossed"] if crossed is None else int(bool(crossed))
        new_x = row["x"] if x is None else _validate_checkpoint_coordinate(x, "x")
        new_y = row["y"] if y is None else _validate_checkpoint_coordinate(y, "y")
        conn.execute(
            "UPDATE checkpoints SET title=?,description=?,owner=?,effort=?,crossed=?,x=?,y=?,updated_at=? WHERE id=?",
            (new_title,
             row["description"] if description is None else str(description).strip(),
             row["owner"] if owner is None else str(owner).strip(),
             new_effort, new_crossed, new_x, new_y, _now(), checkpoint_id),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT c.*,p.slug AS project_slug FROM checkpoints c JOIN projects p ON p.id=c.project_id WHERE c.id=?",
            (checkpoint_id,),
        ).fetchone()
        return _checkpoint_from_row(updated)
    except (TypeError, ValueError):
        raise KanbanError("Оценка усилий должна быть неотрицательным числом человеко-дней")
    finally:
        conn.close()


def create_checkpoint_link(db_path, from_id: int, to_id: int) -> dict:
    """Создаёт направленную связь; карта остаётся ацикличной."""
    if from_id == to_id:
        raise KanbanError("Нельзя связать точку саму с собой")
    conn = db.connect(db_path)
    try:
        points = conn.execute(
            "SELECT id,project_id FROM checkpoints WHERE id IN (?,?)", (from_id, to_id)
        ).fetchall()
        by_id = {point["id"]: point for point in points}
        if from_id not in by_id or to_id not in by_id:
            missing = from_id if from_id not in by_id else to_id
            raise KanbanError(f"Контрольная точка #{missing} не найдена")
        if by_id[from_id]["project_id"] != by_id[to_id]["project_id"]:
            raise KanbanError("Можно связывать только точки одного проекта")
        reachable = conn.execute(
            "WITH RECURSIVE reachable(id) AS ("
            "SELECT to_id FROM checkpoint_links WHERE from_id=? "
            "UNION SELECT l.to_id FROM checkpoint_links l JOIN reachable r ON l.from_id=r.id) "
            "SELECT 1 FROM reachable WHERE id=? LIMIT 1",
            (to_id, from_id),
        ).fetchone()
        if reachable:
            raise KanbanError("Связь создаст цикл на карте; выберите другое направление")
        try:
            conn.execute(
                "INSERT INTO checkpoint_links(from_id,to_id) VALUES(?,?)", (from_id, to_id)
            )
        except sqlite3.IntegrityError:
            raise KanbanError("Такая связь уже существует")
        conn.commit()
        return {"from_id": from_id, "to_id": to_id}
    finally:
        conn.close()


def delete_checkpoint_link(db_path, from_id: int, to_id: int) -> None:
    conn = db.connect(db_path)
    try:
        cur = conn.execute(
            "DELETE FROM checkpoint_links WHERE from_id=? AND to_id=?", (from_id, to_id)
        )
        if cur.rowcount == 0:
            raise KanbanError(f"Связь #{from_id} → #{to_id} не найдена")
        conn.commit()
    finally:
        conn.close()


def delete_checkpoint(db_path, checkpoint_id: int) -> None:
    conn = db.connect(db_path)
    try:
        cur = conn.execute("DELETE FROM checkpoints WHERE id=?", (checkpoint_id,))
        if cur.rowcount == 0:
            raise KanbanError(f"Контрольная точка #{checkpoint_id} не найдена")
        conn.commit()
    finally:
        conn.close()
