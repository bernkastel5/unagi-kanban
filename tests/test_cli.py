"""Тесты CLI: JSON-протокол, коды выхода, интерактивный режим (через stdin)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = [sys.executable, "-m", "unagi_kanban.cli"]


def run_cli(db, *args):
    return subprocess.run(
        CLI + ["--db", db, "--no-color"] + list(args),
        capture_output=True, text=True,
    )


class CliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self._tmp.name) / "test.db")

    def tearDown(self):
        self._tmp.cleanup()

    def test_flow_end_to_end(self):
        r = run_cli(self.db, "projects", "new", "Тест-проект")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("test-proekt", r.stdout)

        r = run_cli(self.db, "tasks", "add", "Сделать X", "-p", "test-proekt",
                    "--desc", "описание", "--priority", "high", "--due", "2026-12-01",
                    "-l", "dev")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Сделать X", r.stdout)
        self.assertIn("команда для агента", r.stdout)  # snippet печатается

        # json-протокол
        r = run_cli(self.db, "--json", "tasks", "show", "1")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["title"], "Сделать X")
        self.assertEqual(payload["data"]["labels"], ["dev"])
        self.assertIn("text", payload)

        r = run_cli(self.db, "tasks", "move", "1", "review")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_cli(self.db, "tasks", "done", "1")
        self.assertEqual(r.returncode, 0, r.stderr)

        r = run_cli(self.db, "board")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Готово", r.stdout)

        r = run_cli(self.db, "stats")
        self.assertIn("готово: 1 (100%)", r.stdout)

    def test_flow_commands_and_agent_json(self):
        run_cli(self.db, "projects", "new", "P")
        r = run_cli(self.db, "flow", "status", "-p", "p", "waiting")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("команда для агента", r.stdout)

        r = run_cli(self.db, "flow", "point-add", "-p", "p", "Нужен доступ",
                    "--desc", "Ждём клиента", "--owner", "PM", "--effort", "2.5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Точка #1 добавлена", r.stdout)

        r = run_cli(self.db, "--json", "flow", "ls", "-p", "p")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["data"][0]["status"], "waiting")
        self.assertEqual(payload["data"][0]["checkpoints"][0]["owner"], "PM")

        r = run_cli(self.db, "flow", "point-cross", "1")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_cli(self.db, "flow", "point-edit", "1", "--owner", "Tech lead", "--x", "300", "--y", "125")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--x 300", r.stdout)
        self.assertIn("--y 125", r.stdout)
        r = run_cli(self.db, "flow", "point-reopen", "1")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_cli(self.db, "flow", "point-add", "-p", "p", "Выпустить токен")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_cli(self.db, "flow", "point-link", "1", "2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("создана", r.stdout)
        r = run_cli(self.db, "flow", "point-unlink", "1", "2")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_cli(self.db, "flow", "point-rm", "1", "--force")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_errors(self):
        r = run_cli(self.db, "tasks", "add", "X", "-p", "nope")
        self.assertEqual(r.returncode, 1)
        self.assertIn("не найден", r.stderr)

        r = run_cli(self.db, "--json", "tasks", "add", "X", "-p", "nope")
        self.assertEqual(r.returncode, 1)
        payload = json.loads(r.stdout)
        self.assertFalse(payload["ok"])
        self.assertIn("error", payload)

        r = run_cli(self.db, "tasks", "rm", "999", "--force")
        self.assertEqual(r.returncode, 1)

        r = run_cli(self.db, "tasks", "rm", "999")  # без --force
        self.assertEqual(r.returncode, 1)

        r = run_cli(self.db, "projects", "rm", "x")
        self.assertEqual(r.returncode, 1)  # требует --force

    def test_json_mutation_output(self):
        run_cli(self.db, "projects", "new", "P")
        r = run_cli(self.db, "--json", "tasks", "add", "Задача", "-p", "p")
        payload = json.loads(r.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["status"], "todo")

    def test_interactive_mode(self):
        script = (
            'projects new Интерактив\n'
            'kanban tasks add "Задача из REPL" -p interaktiv\n'
            'tasks\n'
            'statuses ls -p interaktiv\n'
            'exit\n'
        )
        r = subprocess.run(
            CLI + ["--db", self.db, "--no-color"],
            input=script, capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Задача из REPL", r.stdout)
        self.assertIn("Готово", r.stdout)  # statuses ls показывает все 4 статуса
        self.assertIn("команда для агента", r.stdout)

    def test_help_and_version(self):
        r = run_cli(self.db, "help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("kanban tasks add", r.stdout)
        r = run_cli(self.db, "--version")
        self.assertEqual(r.returncode, 0)


    def test_guards(self):
        r = run_cli(self.db, "tasks", "add", "X")            # нет -p
        self.assertEqual(r.returncode, 1)
        self.assertIn("Укажите проект", r.stderr)
        run_cli(self.db, "projects", "new", "P")
        run_cli(self.db, "tasks", "add", "T", "-p", "p")
        r = run_cli(self.db, "tasks", "due", "1")            # ни даты, ни --clear
        self.assertEqual(r.returncode, 1)
        self.assertIn("Укажите дату", r.stderr)

    def test_json_board(self):
        run_cli(self.db, "projects", "new", "P")
        run_cli(self.db, "tasks", "add", "T", "-p", "p")
        r = run_cli(self.db, "--json", "board")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        col = payload["data"][0]["columns"][0]
        self.assertEqual(col["status"]["name"], "todo")
        self.assertEqual(col["tasks"][0]["title"], "T")

    def test_hierarchy_commands_and_agent_prompt(self):
        run_cli(self.db, "projects", "new", "P")
        run_cli(self.db, "tasks", "add", "Root", "-p", "p")
        r = run_cli(
            self.db, "tasks", "add", "Child", "-p", "p", "--parent", "1",
            "--progress", "40",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("родитель:   #1", r.stdout)

        r = run_cli(self.db, "--json", "tasks", "tree", "-p", "p")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["data"][0]["task"]["title"], "Root")
        self.assertEqual(payload["data"][0]["children"][0]["task"]["title"], "Child")

        r = run_cli(self.db, "tasks", "parent", "2", "--clear")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("родитель:   —", r.stdout)

        run_cli(self.db, "statuses", "add", "-p", "p", "blocked", "--label", "Стоп")
        r = run_cli(self.db, "agent-prompt", "-p", "p")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("точный slug для всех команд: p", r.stdout)
        self.assertIn(
            "Разрешённые machine-statuses этого проекта: "
            "todo, in_progress, review, done, blocked",
            r.stdout,
        )
        self.assertIn("НИКОГДА не используй `kanban tasks update`", r.stdout)
        self.assertIn("ID никогда не является UUID", r.stdout)
        self.assertIn("пиши `&&`, не `&amp;&amp;`", r.stdout)
        self.assertIn("НЕ могут быть итоговой", r.stdout)
        self.assertIn("САМОПРОВЕРКА ПЕРЕД ОТВЕТОМ", r.stdout)
        self.assertIn("Команда для обновления Kanban", r.stdout)

    def test_json_bare_tasks_has_canonical_command_name(self):
        run_cli(self.db, "projects", "new", "P")
        r = run_cli(self.db, "--json", "tasks", "-p", "p")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["command"], "tasks")
        self.assertNotIn("None", payload["command"])

    def test_cli_repeated_labels_filter(self):
        run_cli(self.db, "projects", "new", "P")
        run_cli(self.db, "tasks", "add", "Both", "-p", "p", "-l", "a", "-l", "b")
        run_cli(self.db, "tasks", "add", "Only", "-p", "p", "-l", "a")
        r = run_cli(self.db, "tasks", "-p", "p", "-l", "a", "-l", "b")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Both", r.stdout)
        self.assertNotIn("Only", r.stdout)


if __name__ == "__main__":
    unittest.main()
