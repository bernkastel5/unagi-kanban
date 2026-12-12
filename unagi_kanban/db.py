"""Подключение к SQLite и схема БД.

Единственный источник данных — SQLite-файл. Расположение по умолчанию:
~/.local/share/kanban/kanban.db; переопределяется переменной KANBAN_HOME
(каталог) или флагом --db (путь к файлу).

Схема спроектирована так, чтобы её можно было перенести на серверный
движок (PostgreSQL и т.п.) без изменения репозитория: внешние ключи,
каскадное удаление, никаких sqlite-специфичных типов.
"""

import os
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id          INTEGER PRIMARY KEY,
    slug        TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS statuses (
    id         INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,          -- машинное имя: 'todo', 'in_progress', ...
    label      TEXT NOT NULL,          -- отображаемое имя: 'В работе', ...
    position   INTEGER NOT NULL,
    UNIQUE (project_id, name)
);

CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY,
    project_id  INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    status_id   INTEGER NOT NULL REFERENCES statuses(id),
    title       TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    priority    TEXT NOT NULL DEFAULT 'medium',   -- low | medium | high
    progress    INTEGER NOT NULL DEFAULT 0,       -- 0..100
    due_date    TEXT,                             -- ISO 'YYYY-MM-DD' или NULL
    parent_id   INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS labels (
    id         INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    UNIQUE (project_id, name)
);

CREATE TABLE IF NOT EXISTS task_labels (
    task_id  INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    label_id INTEGER NOT NULL REFERENCES labels(id) ON DELETE CASCADE,
    PRIMARY KEY (task_id, label_id)
);

CREATE INDEX IF NOT EXISTS idx_tasks_project_status ON tasks (project_id, status_id);
CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks (due_date);

CREATE TABLE IF NOT EXISTS project_flow (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'stopped',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS checkpoints (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    owner TEXT NOT NULL DEFAULT '',
    effort REAL NOT NULL DEFAULT 0,
    crossed INTEGER NOT NULL DEFAULT 0,
    position   INTEGER NOT NULL,
    x          REAL NOT NULL DEFAULT 500,
    y          REAL NOT NULL DEFAULT 225,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS checkpoint_links (
    from_id INTEGER NOT NULL REFERENCES checkpoints(id) ON DELETE CASCADE,
    to_id   INTEGER NOT NULL REFERENCES checkpoints(id) ON DELETE CASCADE,
    PRIMARY KEY (from_id, to_id),
    CHECK (from_id <> to_id)
);

CREATE INDEX IF NOT EXISTS idx_checkpoints_project_position ON checkpoints (project_id, position);
CREATE INDEX IF NOT EXISTS idx_checkpoint_links_to ON checkpoint_links (to_id);
"""

DEFAULT_HOME = Path.home() / ".local" / "share" / "kanban"


def default_db_path() -> Path:
    """Путь к БД по умолчанию: $KANBAN_HOME/kanban.db или ~/.local/share/kanban/kanban.db."""
    env = os.environ.get("KANBAN_HOME")
    if env:
        return Path(env) / "kanban.db"
    return DEFAULT_HOME / "kanban.db"


def connect(db_path) -> sqlite3.Connection:
    """Открывает соединение. row_factory=Row, внешние ключи включены."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Доводит существующую БД до текущей схемы без потери данных."""
    task_columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)")}
    if "parent_id" not in task_columns:
        conn.execute(
            "ALTER TABLE tasks ADD COLUMN parent_id INTEGER "
            "REFERENCES tasks(id) ON DELETE CASCADE"
        )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks (parent_id)")

    checkpoint_columns = {row["name"] for row in conn.execute("PRAGMA table_info(checkpoints)")}
    migrate_map_coordinates = "x" not in checkpoint_columns or "y" not in checkpoint_columns
    if "x" not in checkpoint_columns:
        conn.execute("ALTER TABLE checkpoints ADD COLUMN x REAL NOT NULL DEFAULT 500")
    if "y" not in checkpoint_columns:
        conn.execute("ALTER TABLE checkpoints ADD COLUMN y REAL NOT NULL DEFAULT 225")
    if migrate_map_coordinates:
        for project in conn.execute("SELECT DISTINCT project_id FROM checkpoints"):
            points = conn.execute(
                "SELECT id,position FROM checkpoints WHERE project_id=? ORDER BY position,id",
                (project["project_id"],),
            ).fetchall()
            for index, point in enumerate(points):
                conn.execute(
                    "UPDATE checkpoints SET x=?,y=? WHERE id=?",
                    (130 + (index % 4) * 245, 75 + ((index // 4) % 3) * 140, point["id"]),
                )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS checkpoint_links ("
        "from_id INTEGER NOT NULL REFERENCES checkpoints(id) ON DELETE CASCADE,"
        "to_id INTEGER NOT NULL REFERENCES checkpoints(id) ON DELETE CASCADE,"
        "PRIMARY KEY (from_id,to_id), CHECK (from_id <> to_id))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_checkpoint_links_to ON checkpoint_links (to_id)")


def init_db(db_path) -> None:
    """Создаёт каталог и таблицы, затем применяет идемпотентные миграции."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()
