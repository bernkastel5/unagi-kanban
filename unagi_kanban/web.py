"""Локальный HTTP-сервер графического интерфейса.

Только стандартная библиотека. API намеренно тонкий: все проверки и
изменения проходят через repo.py, как и команды CLI.
"""

import json
import socket
import threading
import webbrowser
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .repo import (
    MAX_TASK_DEPTH,
    KanbanError,
    add_status,
    create_checkpoint,
    create_checkpoint_link,
    create_project,
    create_task,
    delete_checkpoint,
    delete_checkpoint_link,
    delete_project,
    delete_task,
    get_project,
    get_task,
    list_projects,
    list_flow,
    list_statuses,
    list_tasks,
    mark_done,
    rename_status,
    reorder_task,
    set_flow_status,
    stats,
    update_checkpoint,
    update_project,
    update_task,
)

_PAGE_PATH = Path(__file__).with_name("web") / "index.html"
_MAX_BODY_BYTES = 1_000_000


def _labels(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return [item.strip() for item in value if item.strip()]
    raise KanbanError("Метки должны быть строкой через запятую или списком строк")


def _optional_int(value, field: str) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise KanbanError(f"Поле {field!r} должно быть целым числом")


def _state(db_path, project_slug: str | None = None) -> dict:
    projects = list_projects(db_path)
    if not projects:
        return {
            "projects": [], "project": None, "statuses": [], "tasks": [],
            "overview": [], "flow": [], "max_depth": MAX_TASK_DEPTH,
        }
    project = get_project(db_path, project_slug) if project_slug else projects[0]
    return {
        "projects": [asdict(item) for item in projects],
        "project": asdict(project),
        "statuses": [asdict(item) for item in list_statuses(db_path, project.slug)],
        "tasks": [asdict(item) for item in list_tasks(db_path, project_slug=project.slug)],
        "overview": stats(db_path),
        "flow": list_flow(db_path),
        "max_depth": MAX_TASK_DEPTH,
    }


def _handler_class(db_path):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"unagi-kanban/{__version__}"

        def log_message(self, fmt, *args):
            # Обычный access-log полезен при локальной диагностике.
            super().log_message(fmt, *args)

        def _json(self, data, status: int = 200):
            body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _ok(self, data=None, status: int = 200):
            self._json({"ok": True, "data": data if data is not None else {}}, status)

        def _error(self, error: Exception, status: int = 400):
            self._json({"ok": False, "error": str(error)}, status)

        def _body(self) -> dict:
            raw_length = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_length)
            except ValueError:
                raise KanbanError("Некорректный Content-Length")
            if length < 0 or length > _MAX_BODY_BYTES:
                raise KanbanError("Тело запроса слишком велико")
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise KanbanError("Тело запроса должно быть корректным JSON")
            if not isinstance(data, dict):
                raise KanbanError("JSON-запрос должен быть объектом")
            return data

        def _parts(self, parsed) -> list[str]:
            return [unquote(part) for part in parsed.path.strip("/").split("/") if part]

        def do_GET(self):
            try:
                parsed = urlparse(self.path)
                if parsed.path in ("/", "/index.html"):
                    body = _PAGE_PATH.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path == "/api/state":
                    query = parse_qs(parsed.query)
                    project = query.get("project", [None])[0]
                    self._ok(_state(db_path, project))
                    return
                self._error(KanbanError("Адрес не найден"), 404)
            except KanbanError as error:
                self._error(error)
            except Exception as error:  # граница HTTP: не роняем сервер целиком
                self._error(RuntimeError(f"Внутренняя ошибка: {error}"), 500)

        def do_POST(self):
            try:
                parsed = urlparse(self.path)
                parts = self._parts(parsed)
                data = self._body()
                if parts == ["api", "projects"]:
                    project = create_project(
                        db_path, data.get("name", ""), slug=data.get("slug") or None,
                        description=data.get("description", ""),
                    )
                    self._ok(asdict(project), 201)
                    return
                if parts == ["api", "statuses"]:
                    status = add_status(
                        db_path, data.get("project", ""), data.get("name", ""),
                        label=data.get("label") or None,
                    )
                    self._ok(asdict(status), 201)
                    return
                if parts == ["api", "flow", "status"]:
                    self._ok(set_flow_status(
                        db_path, data.get("project", ""), data.get("status", "")
                    ))
                    return
                if parts == ["api", "checkpoints"]:
                    checkpoint = create_checkpoint(
                        db_path, data.get("project", ""), data.get("title", ""),
                        description=data.get("description", ""),
                        owner=data.get("owner", ""), effort=data.get("effort", 0),
                        x=data.get("x"), y=data.get("y"),
                    )
                    self._ok(asdict(checkpoint), 201)
                    return
                if parts == ["api", "checkpoint-links"]:
                    link = create_checkpoint_link(
                        db_path, int(data.get("from_id", 0)), int(data.get("to_id", 0))
                    )
                    self._ok(link, 201)
                    return
                if parts == ["api", "tasks"]:
                    task = create_task(
                        db_path,
                        data.get("project", ""),
                        data.get("title", ""),
                        status=data.get("status") or "todo",
                        description=data.get("description", ""),
                        priority=data.get("priority") or "medium",
                        progress=int(data.get("progress", 0)),
                        due_date=data.get("due_date") or None,
                        labels=_labels(data.get("labels")),
                        parent_id=_optional_int(data.get("parent_id"), "parent_id"),
                    )
                    self._ok(asdict(task), 201)
                    return
                if len(parts) == 4 and parts[:2] == ["api", "tasks"]:
                    task_id = int(parts[2])
                    if parts[3] == "done":
                        self._ok(asdict(mark_done(db_path, task_id)))
                        return
                    if parts[3] == "reorder":
                        reorder_task(db_path, task_id, data.get("direction", ""))
                        self._ok(asdict(get_task(db_path, task_id)))
                        return
                self._error(KanbanError("Адрес не найден"), 404)
            except (KanbanError, ValueError, TypeError) as error:
                self._error(error)
            except Exception as error:
                self._error(RuntimeError(f"Внутренняя ошибка: {error}"), 500)

        def do_PATCH(self):
            try:
                parsed = urlparse(self.path)
                parts = self._parts(parsed)
                data = self._body()
                if len(parts) == 3 and parts[:2] == ["api", "projects"]:
                    project = update_project(
                        db_path,
                        parts[2],
                        name=data.get("name") if "name" in data else None,
                        slug=data.get("slug") if "slug" in data else None,
                        description=data.get("description") if "description" in data else None,
                    )
                    self._ok(asdict(project))
                    return
                if len(parts) == 3 and parts[:2] == ["api", "checkpoints"]:
                    checkpoint_id = int(parts[2])
                    crossed = data.get("crossed") if "crossed" in data else None
                    if crossed is not None and not isinstance(crossed, bool):
                        raise KanbanError("Поле crossed должно быть true или false")
                    checkpoint = update_checkpoint(
                        db_path, checkpoint_id,
                        title=data.get("title") if "title" in data else None,
                        description=data.get("description") if "description" in data else None,
                        owner=data.get("owner") if "owner" in data else None,
                        effort=data.get("effort") if "effort" in data else None,
                        crossed=crossed,
                        x=data.get("x") if "x" in data else None,
                        y=data.get("y") if "y" in data else None,
                    )
                    self._ok(asdict(checkpoint))
                    return
                if len(parts) == 3 and parts[:2] == ["api", "statuses"]:
                    status = rename_status(
                        db_path, data.get("project", ""), parts[2], data.get("label", "")
                    )
                    self._ok(asdict(status))
                    return
                if len(parts) == 3 and parts[:2] == ["api", "tasks"]:
                    task_id = int(parts[2])
                    current = get_task(db_path, task_id)
                    desired_labels = _labels(data["labels"]) if "labels" in data else current.labels
                    due_supplied = "due_date" in data
                    due_value = data.get("due_date")
                    parent_supplied = "parent_id" in data
                    progress = int(data["progress"]) if "progress" in data else None
                    task = update_task(
                        db_path,
                        task_id,
                        title=data.get("title") if "title" in data else None,
                        description=data.get("description") if "description" in data else None,
                        status=data.get("status") if "status" in data else None,
                        priority=data.get("priority") if "priority" in data else None,
                        progress=progress,
                        due_date=due_value if due_supplied and due_value else None,
                        clear_due=due_supplied and not due_value,
                        labels_add=sorted(set(desired_labels) - set(current.labels)),
                        labels_remove=sorted(set(current.labels) - set(desired_labels)),
                        parent_id=_optional_int(data.get("parent_id"), "parent_id"),
                        change_parent=parent_supplied,
                    )
                    self._ok(asdict(task))
                    return
                self._error(KanbanError("Адрес не найден"), 404)
            except (KanbanError, ValueError, TypeError) as error:
                self._error(error)
            except Exception as error:
                self._error(RuntimeError(f"Внутренняя ошибка: {error}"), 500)

        def do_DELETE(self):
            try:
                parsed = urlparse(self.path)
                parts = self._parts(parsed)
                query = parse_qs(parsed.query)
                if parts == ["api", "checkpoint-links"]:
                    from_id = int(query.get("from_id", [""])[0])
                    to_id = int(query.get("to_id", [""])[0])
                    delete_checkpoint_link(db_path, from_id, to_id)
                    self._ok({"from_id": from_id, "to_id": to_id})
                    return
                force = query.get("force", [""])[0].lower() == "true"
                if not force:
                    raise KanbanError("Необратимая операция требует параметр ?force=true")
                if len(parts) == 3 and parts[:2] == ["api", "projects"]:
                    delete_project(db_path, parts[2], force=True)
                    self._ok({"slug": parts[2]})
                    return
                if len(parts) == 3 and parts[:2] == ["api", "tasks"]:
                    task_id = int(parts[2])
                    delete_task(db_path, task_id)
                    self._ok({"id": task_id})
                    return
                if len(parts) == 3 and parts[:2] == ["api", "checkpoints"]:
                    checkpoint_id = int(parts[2])
                    delete_checkpoint(db_path, checkpoint_id)
                    self._ok({"id": checkpoint_id})
                    return
                self._error(KanbanError("Адрес не найден"), 404)
            except (KanbanError, ValueError) as error:
                self._error(error)
            except Exception as error:
                self._error(RuntimeError(f"Внутренняя ошибка: {error}"), 500)

    return Handler


def make_server(db_path, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    """Создаёт сервер; вынесено отдельно для интеграционных тестов."""
    if not 0 <= port <= 65535:
        raise KanbanError("Порт должен быть в диапазоне 0..65535")
    server = ThreadingHTTPServer((host, port), _handler_class(db_path))
    server.daemon_threads = True
    return server


def _lan_address() -> str | None:
    """Определяет основной IPv4 адрес без отправки данных в сеть."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 80))  # TEST-NET-1: только выбор маршрута, UDP-пакет не отправляется
        address = probe.getsockname()[0]
        return address if address and not address.startswith("127.") else None
    except OSError:
        return None
    finally:
        probe.close()


def serve(db_path, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    """Запускает GUI до Ctrl+C."""
    try:
        server = make_server(db_path, host, port)
    except OSError as error:
        raise KanbanError(f"Не удалось запустить GUI на {host}:{port}: {error}")
    actual_port = server.server_address[1]
    browser_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{browser_host}:{actual_port}/"
    print(f"unagi-kanban GUI: {url}")
    if host not in ("127.0.0.1", "localhost", "::1"):
        lan_address = _lan_address() if host in ("0.0.0.0", "::") else host
        if lan_address:
            print(f"Прямое подключение с другого устройства в сети: http://{lan_address}:{actual_port}/")
        print("Внимание: сервер доступен по сети и не имеет аутентификации; используйте только доверенную сеть.")
    if open_browser:
        threading.Timer(0.2, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановка GUI…")
    finally:
        server.server_close()
