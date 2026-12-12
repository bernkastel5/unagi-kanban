"""Интеграционные тесты локального HTTP API графического интерфейса."""

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from unagi_kanban import db
from unagi_kanban.web import make_server


class WebTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self._tmp.name) / "test.db")
        db.init_db(self.db)
        self.server = make_server(self.db, "127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self._tmp.cleanup()

    def request(self, path, method="GET", data=None):
        body = None if data is None else json.dumps(data).encode("utf-8")
        request = urllib.request.Request(
            self.base + path,
            data=body,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=2) as response:
                return response.status, response.read(), response.headers.get_content_type()
        except urllib.error.HTTPError as error:
            return error.code, error.read(), error.headers.get_content_type()

    def test_page_and_crud_api(self):
        status, body, content_type = self.request("/")
        self.assertEqual(status, 200)
        self.assertEqual(content_type, "text/html")
        page = body.decode("utf-8")
        self.assertIn("Unagi Kanban", page)
        self.assertIn('id="themeBtn"', page)
        self.assertIn(':root[data-theme="dark"]', page)
        self.assertIn("grid-template-columns:repeat(3,96px)", page)
        self.assertIn('id="overviewViewBtn"', page)
        self.assertIn('id="projectSearch"', page)
        self.assertIn('id="flowViewBtn"', page)
        self.assertIn("flow-status", page)
        self.assertIn("checkpoint-map", page)
        self.assertIn("mapPointClick", page)
        self.assertIn("Связать точки", page)
        self.assertIn("word-break:break-word", page)
        self.assertIn("M2 2 L16 9 L2 16", page)
        self.assertIn("wrapMapTitle", page)
        self.assertIn("titleMarkup", page)
        self.assertIn("unagi-flow-columns", page)
        self.assertIn("unagi-flow-hidden", page)
        self.assertIn("toggleFlowProjectVisibility", page)
        self.assertIn("unagi-favorites", page)
        self.assertNotIn("локальная доска</small>", page)

        status, body, _ = self.request(
            "/api/projects", "POST", {"name": "Веб-проект", "slug": "web"}
        )
        self.assertEqual(status, 201)
        project = json.loads(body)["data"]
        self.assertEqual(project["slug"], "web")

        _, body, _ = self.request(
            "/api/tasks", "POST",
            {"project": "web", "title": "Root", "progress": 90},
        )
        root = json.loads(body)["data"]
        _, body, _ = self.request(
            "/api/tasks", "POST",
            {"project": "web", "title": "Child", "parent_id": root["id"], "progress": 40},
        )
        child = json.loads(body)["data"]

        _, body, _ = self.request("/api/state?project=web")
        state = json.loads(body)["data"]
        root_state = next(task for task in state["tasks"] if task["id"] == root["id"])
        self.assertEqual(root_state["progress"], 40)
        self.assertEqual(root_state["child_count"], 1)
        self.assertEqual(len(state["overview"]), 1)
        self.assertEqual(state["overview"][0]["total"], 2)

        status, body, _ = self.request(
            f"/api/tasks/{child['id']}", "PATCH",
            {"progress": 70, "labels": "gui, test", "due_date": "2026-12-01"},
        )
        self.assertEqual(status, 200, body)
        updated = json.loads(body)["data"]
        self.assertEqual(updated["labels"], ["gui", "test"])

        _, body, _ = self.request("/api/state?project=web")
        state = json.loads(body)["data"]
        root_state = next(task for task in state["tasks"] if task["id"] == root["id"])
        self.assertEqual(root_state["progress"], 70)

        status, body, _ = self.request(f"/api/tasks/{root['id']}", "DELETE")
        self.assertEqual(status, 400)
        self.assertFalse(json.loads(body)["ok"])
        status, _, _ = self.request(f"/api/tasks/{root['id']}?force=true", "DELETE")
        self.assertEqual(status, 200)

    def test_flow_api_is_agent_readable_and_writable(self):
        status, body, _ = self.request(
            "/api/projects", "POST", {"name": "Flow API", "slug": "flow-api"}
        )
        self.assertEqual(status, 201)

        status, body, _ = self.request(
            "/api/flow/status", "POST", {"project": "flow-api", "status": "waiting"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["data"]["status"], "waiting")

        status, body, _ = self.request(
            "/api/checkpoints", "POST",
            {"project": "flow-api", "title": "Ключ API", "description": "Ждём клиента", "owner": "PM", "effort": 1.5},
        )
        self.assertEqual(status, 201, body)
        point = json.loads(body)["data"]
        self.assertFalse(point["crossed"])

        status, body, _ = self.request(f"/api/checkpoints/{point['id']}", "PATCH", {"crossed": True, "x": 250, "y": 150})
        self.assertEqual(status, 200, body)
        updated = json.loads(body)["data"]
        self.assertTrue(updated["crossed"])
        self.assertEqual((updated["x"], updated["y"]), (250, 150))

        status, body, _ = self.request(
            "/api/checkpoints", "POST", {"project": "flow-api", "title": "Проверка релиза"}
        )
        self.assertEqual(status, 201, body)
        second = json.loads(body)["data"]
        status, body, _ = self.request(
            "/api/checkpoint-links", "POST",
            {"from_id": point["id"], "to_id": second["id"]},
        )
        self.assertEqual(status, 201, body)
        status, body, _ = self.request(
            "/api/checkpoint-links", "POST",
            {"from_id": second["id"], "to_id": point["id"]},
        )
        self.assertEqual(status, 400)

        _, body, _ = self.request("/api/state?project=flow-api")
        state = json.loads(body)["data"]
        flow = next(item for item in state["flow"] if item["slug"] == "flow-api")
        self.assertEqual(flow["status"], "waiting")
        self.assertTrue(flow["checkpoints"][0]["crossed"])
        self.assertEqual(flow["links"], [{"from_id": point["id"], "to_id": second["id"]}])

        status, _, _ = self.request(
            f"/api/checkpoint-links?from_id={point['id']}&to_id={second['id']}", "DELETE"
        )
        self.assertEqual(status, 200)
        status, body, _ = self.request(f"/api/checkpoints/{point['id']}", "DELETE")
        self.assertEqual(status, 400)
        status, _, _ = self.request(f"/api/checkpoints/{point['id']}?force=true", "DELETE")
        self.assertEqual(status, 200)

    def test_project_edit_api(self):
        self.request(
            "/api/projects", "POST", {"name": "Старое", "slug": "old", "description": "before"}
        )
        self.request("/api/projects", "POST", {"name": "Другое", "slug": "other"})
        status, body, _ = self.request(
            "/api/projects/old", "PATCH",
            {"name": "Новое", "slug": "new", "description": "after"},
        )
        self.assertEqual(status, 200, body)
        project = json.loads(body)["data"]
        self.assertEqual(project["slug"], "new")
        self.assertEqual(project["name"], "Новое")
        self.assertEqual(project["description"], "after")

        status, body, _ = self.request(
            "/api/projects/new", "PATCH", {"slug": "other"}
        )
        self.assertEqual(status, 400)
        self.assertIn("уже существует", json.loads(body)["error"])

    def test_api_validation(self):
        status, body, _ = self.request("/api/projects", "POST", {"name": ""})
        self.assertEqual(status, 400)
        self.assertIn("не может быть пустым", json.loads(body)["error"])

        status, body, _ = self.request("/api/no-such-route")
        self.assertEqual(status, 404)
        self.assertFalse(json.loads(body)["ok"])


if __name__ == "__main__":
    unittest.main()
