"""Тесты слоя данных (repo) на временной БД."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from unagi_kanban import db, repo
from unagi_kanban.repo import KanbanError


class RepoTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self._tmp.name) / "test.db")
        db.init_db(self.db)

    def tearDown(self):
        self._tmp.cleanup()

    def test_project_crud_and_slug_auto(self):
        p1 = repo.create_project(self.db, "Мой Проект!")
        self.assertEqual(p1.slug, "moy-proekt")  # транслит + slugify
        p2 = repo.create_project(self.db, "Мой Проект")
        self.assertEqual(p2.slug, "moy-proekt-2")  # уникализация
        self.assertEqual(len(repo.list_projects(self.db)), 2)
        repo.delete_project(self.db, p1.slug, force=True)
        self.assertEqual(len(repo.list_projects(self.db)), 1)
        with self.assertRaises(KanbanError):
            repo.delete_project(self.db, p2.slug)  # без --force

    def test_update_project(self):
        project = repo.create_project(self.db, "Старое имя", slug="old", description="old")
        task = repo.create_task(self.db, project.slug, "Task")
        updated = repo.update_project(
            self.db, project.slug, name="Новое имя", slug="new-slug", description="new"
        )
        self.assertEqual(updated.slug, "new-slug")
        self.assertEqual(updated.name, "Новое имя")
        self.assertEqual(updated.description, "new")
        self.assertEqual(repo.get_task(self.db, task.id).project_slug, "new-slug")

        repo.create_project(self.db, "Other", slug="other")
        with self.assertRaises(KanbanError):
            repo.update_project(self.db, updated.slug, slug="other")
        with self.assertRaises(KanbanError):
            repo.update_project(self.db, updated.slug, name="  ")
        with self.assertRaises(KanbanError):
            repo.update_project(self.db, updated.slug, slug="  ")

    def test_default_statuses_created(self):
        p = repo.create_project(self.db, "P")
        names = [s.name for s in repo.list_statuses(self.db, p.slug)]
        self.assertEqual(names, ["todo", "in_progress", "review", "done"])

    def test_project_flow_and_checkpoints(self):
        project = repo.create_project(self.db, "Flow", slug="flow")
        initial = repo.list_flow(self.db)[0]
        self.assertEqual(initial["status"], "stopped")
        self.assertEqual(initial["checkpoints"], [])

        self.assertEqual(repo.set_flow_status(self.db, project.slug, "running")["status"], "running")
        with self.assertRaises(KanbanError):
            repo.set_flow_status(self.db, project.slug, "green")

        point = repo.create_checkpoint(
            self.db, project.slug, "API доступ", "Нужен токен", "Backend", 2.5
        )
        self.assertEqual(point.project_slug, "flow")
        self.assertEqual(point.effort, 2.5)
        self.assertEqual((point.x, point.y), (130.0, 75.0))
        self.assertFalse(point.crossed)
        updated = repo.update_checkpoint(
            self.db, point.id, owner="Platform", effort=1.5, crossed=True, x=345, y=210
        )
        self.assertEqual(updated.owner, "Platform")
        self.assertEqual((updated.x, updated.y), (345.0, 210.0))
        self.assertTrue(updated.crossed)
        second = repo.create_checkpoint(self.db, project.slug, "Проверить квоту")
        link = repo.create_checkpoint_link(self.db, point.id, second.id)
        self.assertEqual(link, {"from_id": point.id, "to_id": second.id})
        self.assertEqual(repo.list_flow(self.db)[0]["links"], [link])
        with self.assertRaises(KanbanError):
            repo.create_checkpoint_link(self.db, second.id, point.id)  # цикл
        with self.assertRaises(KanbanError):
            repo.create_checkpoint_link(self.db, point.id, second.id)  # дубликат
        with self.assertRaises(KanbanError):
            repo.create_checkpoint_link(self.db, point.id, point.id)  # самоссылка
        repo.delete_checkpoint_link(self.db, point.id, second.id)
        listed = repo.list_flow(self.db)[0]["checkpoints"][0]
        self.assertEqual(listed["id"], point.id)
        self.assertTrue(listed["crossed"])
        with self.assertRaises(KanbanError):
            repo.create_checkpoint(self.db, project.slug, "", effort=-1)
        with self.assertRaises(KanbanError):
            repo.update_checkpoint(self.db, point.id, effort=-1)
        with self.assertRaises(KanbanError):
            repo.update_checkpoint(self.db, point.id, x=1001)
        other = repo.create_project(self.db, "Другой поток")
        other_point = repo.create_checkpoint(self.db, other.slug, "Чужой узел")
        with self.assertRaises(KanbanError):
            repo.create_checkpoint_link(self.db, point.id, other_point.id)
        repo.delete_checkpoint(self.db, point.id)
        repo.delete_checkpoint(self.db, second.id)
        self.assertEqual(repo.list_flow(self.db)[0]["checkpoints"], [])

    def test_status_crud(self):
        p = repo.create_project(self.db, "P")
        st = repo.add_status(self.db, p.slug, "deploy", label="Деплой")
        self.assertEqual(st.label, "Деплой")
        with self.assertRaises(KanbanError):
            repo.add_status(self.db, p.slug, "deploy")
        with self.assertRaises(KanbanError):
            repo.add_status(self.db, p.slug, "Не готово")
        renamed = repo.rename_status(self.db, p.slug, "deploy", "Выкладка")
        self.assertEqual(renamed.label, "Выкладка")
        with self.assertRaises(KanbanError):
            repo.rename_status(self.db, p.slug, "nope", "X")

    def test_task_crud_and_validation(self):
        p = repo.create_project(self.db, "P")
        t = repo.create_task(self.db, p.slug, "Задача", priority="high",
                             progress=10, due_date="2026-09-01", labels=["важно"])
        self.assertEqual(t.priority, "high")
        self.assertEqual(t.progress, 10)
        self.assertEqual(t.labels, ["важно"])
        with self.assertRaises(KanbanError):
            repo.create_task(self.db, p.slug, "X", priority="urgent")   # недопустимый приоритет
        with self.assertRaises(KanbanError):
            repo.create_task(self.db, p.slug, "X", progress=101)        # прогресс вне 0..100
        with self.assertRaises(KanbanError):
            repo.create_task(self.db, p.slug, "X", due_date="01.09.2026")  # не ISO
        with self.assertRaises(KanbanError):
            repo.create_task(self.db, p.slug, "")                       # пустое название
        with self.assertRaises(KanbanError):
            repo.create_task(self.db, "нет-такого", "X")                # нет проекта

    def test_move_and_done(self):
        p = repo.create_project(self.db, "P")
        t = repo.create_task(self.db, p.slug, "Задача")
        t2 = repo.move_task(self.db, t.id, "review")
        self.assertEqual(t2.status, "review")
        self.assertEqual(t2.progress, 0)  # move не трогает прогресс
        done = repo.mark_done(self.db, t.id)
        self.assertEqual(done.status, "done")
        self.assertEqual(done.progress, 100)
        with self.assertRaises(KanbanError):
            repo.move_task(self.db, t.id, "нет-такого")

    def test_update_task_fields_and_labels(self):
        p = repo.create_project(self.db, "P")
        t = repo.create_task(self.db, p.slug, "Задача")
        t = repo.update_task(self.db, t.id, title="Новое", progress=50,
                             labels_add=["a", "b"])
        self.assertEqual(t.title, "Новое")
        self.assertEqual(t.progress, 50)
        self.assertEqual(sorted(t.labels), ["a", "b"])
        t = repo.update_task(self.db, t.id, labels_remove=["a"])
        self.assertEqual(t.labels, ["b"])
        with self.assertRaises(KanbanError):
            repo.update_task(self.db, t.id, progress=150)

    def test_reorder(self):
        p = repo.create_project(self.db, "P")
        ids = [repo.create_task(self.db, p.slug, f"T{i}").id for i in range(3)]
        repo.reorder_task(self.db, ids[2], "top")
        order = [t.id for t in repo.list_tasks(self.db, project_slug=p.slug)]
        self.assertEqual(order, [ids[2], ids[0], ids[1]])
        repo.reorder_task(self.db, ids[0], "down")
        order = [t.id for t in repo.list_tasks(self.db, project_slug=p.slug)]
        self.assertEqual(order, [ids[2], ids[1], ids[0]])
        with self.assertRaises(KanbanError):
            repo.reorder_task(self.db, ids[0], "sideways")

    def test_filters(self):
        p = repo.create_project(self.db, "P")
        repo.create_task(self.db, p.slug, "Написать код", labels=["dev"],
                         due_date="2020-01-01")
        repo.create_task(self.db, p.slug, "Выпить чай", status="done")
        self.assertEqual(len(repo.list_tasks(self.db, status="done")), 1)
        self.assertEqual(len(repo.list_tasks(self.db, search="код")), 1)
        self.assertEqual(len(repo.list_tasks(self.db, label="dev")), 1)
        self.assertEqual(len(repo.list_tasks(self.db, has_due=True)), 1)
        self.assertEqual(len(repo.list_tasks(self.db, overdue_only=True)), 1)  # 2020 год

    def test_delete_project_cascades(self):
        p = repo.create_project(self.db, "P")
        t = repo.create_task(self.db, p.slug, "T", labels=["x"])
        checkpoint = repo.create_checkpoint(self.db, p.slug, "Blocker")
        repo.delete_project(self.db, p.slug, force=True)
        with self.assertRaises(KanbanError):
            repo.get_task(self.db, t.id)
        self.assertEqual(repo.list_flow(self.db), [])
        with self.assertRaises(KanbanError):
            repo.update_checkpoint(self.db, checkpoint.id, crossed=True)

    def test_stats(self):
        p = repo.create_project(self.db, "P")
        repo.create_task(self.db, p.slug, "T1")
        repo.create_task(self.db, p.slug, "T2", status="done")
        repo.create_task(self.db, p.slug, "T3", due_date="2020-01-01")
        s = repo.stats(self.db)[0]
        self.assertEqual(s["total"], 3)
        self.assertEqual(s["done"], 1)
        self.assertEqual(s["overdue"], 1)
        self.assertEqual(s["done_percent"], 33)

    def test_board_data(self):
        p = repo.create_project(self.db, "P")
        repo.create_task(self.db, p.slug, "T1")
        board = repo.board_data(self.db)
        self.assertEqual(len(board), 1)
        cols = {c["status"].name: c for c in board[0]["columns"]}
        self.assertEqual(len(cols["todo"]["tasks"]), 1)

    def test_hierarchy_rollup_and_tree(self):
        p = repo.create_project(self.db, "P")
        root = repo.create_task(self.db, p.slug, "Root", progress=90)
        first = repo.create_task(self.db, p.slug, "First", parent_id=root.id, progress=20)
        second = repo.create_task(self.db, p.slug, "Second", parent_id=root.id, progress=80)
        self.assertEqual(repo.get_task(self.db, root.id).progress, 50)

        leaf = repo.create_task(self.db, p.slug, "Leaf", parent_id=first.id, progress=60)
        self.assertEqual(repo.get_task(self.db, first.id).progress, 60)
        self.assertEqual(repo.get_task(self.db, root.id).progress, 70)
        with self.assertRaisesRegex(KanbanError, "вычисляется автоматически"):
            repo.update_task(self.db, root.id, progress=100)

        tree = repo.task_tree_data(self.db, project_slug=p.slug)
        self.assertEqual(tree[0]["task"].id, root.id)
        self.assertEqual({node["task"].id for node in tree[0]["children"]}, {first.id, second.id})
        branch = repo.task_tree_data(self.db, root_id=first.id)
        self.assertEqual(branch[0]["children"][0]["task"].id, leaf.id)

    def test_hierarchy_guards_reparent_and_delete(self):
        p = repo.create_project(self.db, "P")
        other = repo.create_project(self.db, "Other")
        ids = [repo.create_task(self.db, p.slug, "L1").id]
        for level in range(2, 6):
            ids.append(repo.create_task(
                self.db, p.slug, f"L{level}", parent_id=ids[-1]
            ).id)
        with self.assertRaisesRegex(KanbanError, "Максимальная глубина"):
            repo.create_task(self.db, p.slug, "L6", parent_id=ids[-1])
        with self.assertRaisesRegex(KanbanError, "собственного потомка"):
            repo.set_task_parent(self.db, ids[0], ids[-1])
        branch_root = repo.create_task(self.db, p.slug, "Branch")
        repo.create_task(self.db, p.slug, "Branch child", parent_id=branch_root.id)
        with self.assertRaisesRegex(KanbanError, "Максимальная глубина"):
            repo.set_task_parent(self.db, branch_root.id, ids[3])

        foreign = repo.create_task(self.db, other.slug, "Foreign")
        with self.assertRaisesRegex(KanbanError, "одном проекте"):
            repo.set_task_parent(self.db, ids[1], foreign.id)

        parent = repo.create_task(self.db, p.slug, "Average")
        child_a = repo.create_task(self.db, p.slug, "A", parent_id=parent.id, progress=20)
        child_b = repo.create_task(self.db, p.slug, "B", parent_id=parent.id, progress=80)
        repo.set_task_parent(self.db, child_b.id, None)
        self.assertEqual(repo.get_task(self.db, parent.id).progress, 20)
        repo.delete_task(self.db, child_a.id)
        self.assertEqual(repo.get_task(self.db, parent.id).child_count, 0)

    def test_parent_done_keeps_derived_progress(self):
        p = repo.create_project(self.db, "P")
        root = repo.create_task(self.db, p.slug, "Root")
        repo.create_task(self.db, p.slug, "A", parent_id=root.id, progress=25)
        done = repo.mark_done(self.db, root.id)
        self.assertEqual(done.status, "done")
        self.assertEqual(done.progress, 25)

    def test_repeated_label_filter_requires_all(self):
        p = repo.create_project(self.db, "P")
        repo.create_task(self.db, p.slug, "Both", labels=["a", "b"])
        repo.create_task(self.db, p.slug, "Only A", labels=["a"])
        tasks = repo.list_tasks(self.db, project_slug=p.slug, label=["a", "b"])
        self.assertEqual([task.title for task in tasks], ["Both"])

    def test_legacy_database_gets_parent_migration(self):
        legacy = str(Path(self._tmp.name) / "legacy.db")
        parent_column = "    parent_id   INTEGER REFERENCES tasks(id) ON DELETE CASCADE,\n"
        connection = sqlite3.connect(legacy)
        connection.executescript(db.SCHEMA.replace(parent_column, ""))
        connection.close()

        db.init_db(legacy)
        connection = db.connect(legacy)
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(tasks)")}
        indexes = {row["name"] for row in connection.execute("PRAGMA index_list(tasks)")}
        connection.close()
        self.assertIn("parent_id", columns)
        self.assertIn("idx_tasks_parent", indexes)

    def test_legacy_checkpoint_rows_get_map_coordinates(self):
        legacy = str(Path(self._tmp.name) / "legacy-flow.db")
        schema = db.SCHEMA.replace("    x          REAL NOT NULL DEFAULT 500,\n", "")
        schema = schema.replace("    y          REAL NOT NULL DEFAULT 225,\n", "")
        connection = sqlite3.connect(legacy)
        connection.executescript(schema)
        connection.execute(
            "INSERT INTO projects(slug,name,description,created_at) VALUES('old','Old project','','2026-01-01')"
        )
        connection.execute(
            "INSERT INTO checkpoints(project_id,title,position,created_at,updated_at) "
            "VALUES(1,'Old point',0,'2026-01-01','2026-01-01')"
        )
        connection.commit()
        connection.close()

        db.init_db(legacy)
        checkpoint = repo.list_flow(legacy)[0]["checkpoints"][0]
        self.assertEqual((checkpoint["x"], checkpoint["y"]), (130.0, 75.0))


if __name__ == "__main__":
    unittest.main()
