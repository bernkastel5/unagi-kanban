"""CLI: одиночные команды (в т.ч. вставка от агентов) + интерактивный режим.

Протокол для агентов (arena.ai и др.):
  kanban [--db PATH] [--json] <команда>
  — --json выдаёт {"ok": true, "command": …, "data": …, "text": …}
    или {"ok": false, "command": …, "error": "…"} с кодом выхода 1.

Интерактивный режим: `kanban` без аргументов; там же можно вставлять
агентские команды построчно. После мутирующих команд печатается готовая
к вставке команда для агента.
"""

import argparse
import json
import shlex
import shutil
import sys
from dataclasses import asdict
from pathlib import Path

from . import __version__, db
from .render import (
    Color,
    render_board,
    render_stats,
    render_task_detail,
    render_task_tree,
    render_tasks,
)
from .repo import (
    MAX_TASK_DEPTH,
    KanbanError,
    add_status,
    board_data,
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
    list_flow,
    list_projects,
    list_statuses,
    list_tasks,
    mark_done,
    move_task,
    rename_status,
    reorder_task,
    set_flow_status,
    set_task_parent,
    stats,
    task_tree_data,
    update_checkpoint,
    update_task,
)

HELP_TEXT = """\
unagi-kanban — локальная kanban-система v{ver}

ОБОЗНАЧЕНИЯ В СИНТАКСИСЕ
  <значение>       обязательное значение; угловые скобки вводить не надо
  [часть]          необязательная часть; квадратные скобки вводить не надо
  a|b|c            выберите ровно один вариант
  -p / --project   короткая и полная формы одного флага
  Текст с пробелами заключайте в кавычки: "Моя задача".

ЗАПУСК
  kanban
      Терминальная командная оболочка (REPL). help — справка, exit — выход.
  kanban gui [--host 127.0.0.1] [--port 8765] [--no-browser]
      Графический интерфейс в локальном браузере. По умолчанию доступен только
      с этого компьютера и браузер открывается автоматически.
  kanban [--db PATH] [--no-color] [--json] <команда>
      --db PATH     другой SQLite-файл вместо стандартного
      --no-color    отключить ANSI-цвета
      --json        машиночитаемый ответ для скриптов и агентов

ПРОЕКТЫ
  projects new <имя> [--slug <slug>] [--desc <текст>]
      Создать проект и четыре колонки: todo, in_progress, review, done.
      <имя> — отображаемое название, например "Сайт клиента".
      --slug — необязательный короткий машинный идентификатор: латиница,
      цифры и дефисы, например client-site. Если флаг не задан, slug
      создаётся из имени автоматически.
      --desc — необязательное описание назначения проекта.
  projects ls
      Показать проекты и их slug.
  projects rm <slug> --force
      Необратимо удалить проект вместе со статусами, задачами и подзадачами.

СТАТУСЫ (КОЛОНКИ)
  statuses ls -p <project>
      Показать машинные имена и видимые подписи колонок проекта.
  statuses add -p <project> <name> [--label <текст>]
      Добавить колонку в конец. <name> — стабильное машинное имя для команд,
      например blocked. --label — необязательная видимая русская подпись,
      например "Заблокировано"; без неё показывается само <name>.
  statuses rename -p <project> <name> <новая-подпись>
      Изменить только видимую подпись, не ломая команды с машинным <name>.

ЗАДАЧИ И ПОДЗАДАЧИ
  tasks add <название> -p <project> [параметры]
      Полная форма: kanban tasks add "Название" -p <project>.
      Создать корневую задачу. Параметры:
      -s, --status <name>       колонка; по умолчанию todo
      --desc <текст>            подробности или критерий готовности
      --priority low|medium|high  приоритет; по умолчанию medium
      --progress <0..100>       прогресс листовой задачи; по умолчанию 0
      --due <ГГГГ-ММ-ДД>        срок, например 2026-09-30
      -l, --label <метка>       метка; флаг можно повторять
      --parent <id>             сделать подзадачей указанной задачи

  Иерархия ограничена {max_depth} уровнями, корневая задача — уровень 1.
  Статус каждого узла независим. Если появились подзадачи, прогресс родителя
  становится вычисляемым: округлённое среднее прогресса непосредственных
  детей. Их вычисляемые значения поднимаются выше по дереву автоматически.

  tasks [-p <project>] [-s <status>] [-l <метка>] [--search <текст>]
        [--due] [--overdue]
      Список задач. Повторённые -l означают «есть все указанные метки».
      --due оставляет задачи со сроком, --overdue — просроченные незавершённые.
  tasks tree [-p <project>] [--root <id>]
      Дерево задач; --root раскрывает только выбранную ветку.
  tasks show <id>                       полная карточка
  tasks move <id> <status>              перенести в колонку
  tasks start <id>                      перенести в in_progress
  tasks done <id>                       перенести в done; листу поставить 100%
  tasks progress <id> <0..100>          прогресс листа; у родителя он вычисляется
  tasks title <id> <текст>              изменить название
  tasks desc <id> <текст>               изменить описание
  tasks due <id> <ГГГГ-ММ-ДД>           установить срок
  tasks due <id> --clear                снять срок
  tasks priority <id> low|medium|high   изменить приоритет
  tasks labels <id> [-a <метка>] [-r <метка>]
      Добавить/удалить метки; каждый флаг можно повторять.
  tasks parent <id> <parent-id>         привязать к новому родителю
  tasks parent <id> --clear             сделать задачу корневой
  tasks reorder <id> up|down|top|bottom изменить порядок внутри колонки
  tasks rm <id> --force
      Необратимо удалить задачу и всё её поддерево.

ПРОЧЕЕ
  labels ls [-p <project>]   показать метки
  board [-p <project>]       канбан-доска в терминале
  stats                      сводка по всем проектам
  flow ls [-p <project>]     состояние проектов и контрольные точки
  flow status -p <project> running|waiting|stopped
      running — идёт; waiting — ждёт внешнего; stopped — можно ускорить ресурсами.
  flow point-add -p <project> "Название" [--desc "Контекст"] [--owner "Роль"] [--effort 2]
  flow point-edit <id> [--title ...] [--desc ...] [--owner ...] [--effort ...] [--x ...] [--y ...]
  flow point-cross <id> / flow point-reopen <id>
  flow point-link <from-id> <to-id> / flow point-unlink <from-id> <to-id>
  flow point-rm <id> --force
      Контрольные точки — узлы, на которых проект может остановиться.
  agent-prompt [-p <project>]
      Напечатать единый готовый текст для копирования агенту. Если указан
      проект, его точный slug уже будет встроен в инструкцию.
  help                       эта справка

ПРОЕКТ В -p можно задать точным slug или однозначной подстрокой имени.
БД: $KANBAN_HOME/kanban.db либо ~/.local/share/kanban/kanban.db.
"""

AGENT_PROMPT = """UNAGI KANBAN — ЗАКРЫТЫЙ ПРОТОКОЛ КОМАНД ДЛЯ АГЕНТА

КОНТЕКСТ
{project_context}
{status_context}
ID задачи в unagi-kanban — только положительное десятичное целое число, например 7 или 42. ID никогда не является UUID.

ЦЕЛЬ
После каждого реально выполненного шага отрази новое состояние работы. В самом конце ответа выдай раздел «Команда для обновления Kanban» и ровно один bash-блок с одной готовой строкой. Пользователь вставит её в POSIX-совместимый терминал. Сам команду не выполняй.

ЗАКРЫТАЯ ГРАММАТИКА ИЗМЕНЕНИЙ
В итоговом bash-блоке разрешены ТОЛЬКО следующие формы:

1. Создать новую задачу или подзадачу:
`kanban tasks add "Название" -p <project> [-s <status>] [--desc "Описание"] [--priority low|medium|high] [--progress 0..100] [--due ГГГГ-ММ-ДД] [-l <метка>] [--parent <целый-id>]`

2. Изменить существующую задачу с известным целочисленным ID:
`kanban tasks progress <целый-id> <0..100>`
`kanban tasks start <целый-id>`
`kanban tasks move <целый-id> <status>`
`kanban tasks done <целый-id>`
`kanban tasks title <целый-id> "Новое название"`
`kanban tasks desc <целый-id> "Новое описание"`
`kanban tasks due <целый-id> ГГГГ-ММ-ДД`
`kanban tasks due <целый-id> --clear`
`kanban tasks priority <целый-id> low|medium|high`
`kanban tasks labels <целый-id> [-a <метка>] [-r <метка>]`
`kanban tasks parent <целый-id> <целый-parent-id>`
`kanban tasks parent <целый-id> --clear`
`kanban tasks reorder <целый-id> up|down|top|bottom`

3. Состояние проекта и узлы возможной остановки:
`kanban flow status -p <project> running|waiting|stopped`
`kanban flow point-add -p <project> "Название точки" [--desc "Контекст"] [--owner "Роль или владелец"] [--effort 0..10000]`
`kanban flow point-edit <целый-id> [--title "Название"] [--desc "Контекст"] [--owner "Роль"] [--effort 0..10000] [--x 0..1000] [--y 0..450]`
`kanban flow point-cross <целый-id>`
`kanban flow point-reopen <целый-id>`
`kanban flow point-link <from-id> <to-id>` — направленная связь, без циклов.
`kanban flow point-unlink <from-id> <to-id>` — снять связь.
`kanban flow ls [-p <project>]` — чтение; не является командой изменения.
Состояния строго: running = процесс идёт, waiting = ожидание внешнего, stopped = не идёт, но может стартовать при выделении ресурсов.

4. Удалить — только по прямой просьбе пользователя:
`kanban tasks rm <целый-id> --force`
`kanban flow point-rm <целый-id> --force`

Если изменений несколько, соедини полные команды буквальными символами `&&`:
`kanban tasks done 7 && kanban flow point-cross 12`

ЖЁСТКИЕ ЗАПРЕТЫ
- НИКОГДА не используй `kanban tasks update`, `kanban task update`, `kanban tasks set` или любые другие формы вне закрытой грамматики.
- НИКОГДА не используй UUID вместо ID. Значение вида `58586f3b-b27b-4ba5-a6e0-2ebaa70ec3d2` недопустимо.
- НИКОГДА не используй `--status` для изменения существующей задачи. Для статуса используй `tasks move <id> <status>`, `tasks start <id>` или `tasks done <id>`.
- НИКОГДА не придумывай имя статуса и не переводи видимую подпись обратно в machine-name. Используй только точные статусы из контекста. Например, стандартный статус ревью — `review`, а не `in-review`.
- НИКОГДА не помещай в bash-блок `<id>`, `<project>`, `<status>` или другие незаменённые шаблоны.
- НИКОГДА не кодируй shell-оператор как HTML: пиши `&&`, не `&amp;&amp;`.
- Команды чтения `kanban --json tasks -p <project>` и `kanban --json flow ls -p <project>` синтаксически допустимы, но НЕ изменяют Kanban и потому НЕ могут быть итоговой «Командой для обновления Kanban» после выполненного шага.

КАК ВЫБРАТЬ КОМАНДУ
- Работа ещё не записана в Kanban → создай задачу через `tasks add`; если шаг уже завершён, укажи `-s done --progress 100`.
- Задача существует и её настоящий целочисленный ID известен → используй подходящую команду изменения.
- Задача существует, но ID неизвестен → не угадывай. До итогового обновления попроси пользователя выполнить `kanban --json tasks -p <project>` и прислать результат.
- Точка возможной остановки ещё не заведена → `flow point-add`; изменить её известные поля → `flow point-edit`; пройденный узел отмечай `flow point-cross`, отмену отметки — `flow point-reopen`.
- Перед изменением точки с неизвестным ID попроси `kanban --json flow ls -p <project>`; не угадывай ID.
- Выбирай `running`, только если процесс идёт; `waiting`, если он остановлен внешней зависимостью; `stopped`, если он не идёт, но дополнительные людские мощности способны его запустить.
- Для нового дочернего шага используй `tasks add ... --parent <известный-целый-id>`; максимальная глубина — {max_depth} уровней, корень считается уровнем 1.
- У задачи с подзадачами прогресс вычисляется автоматически как среднее непосредственных детей: не применяй к ней `tasks progress`, обновляй листья.
- Статусы родителя и детей независимы.

САМОПРОВЕРКА ПЕРЕД ОТВЕТОМ
1. Каждая команда начинается с `kanban tasks` или `kanban flow` и совпадает с одной разрешённой формой.
2. Все ID — известные положительные целые числа, не UUID.
3. Task-statuses буквально входят в список статусов проекта; flow-state — только running, waiting или stopped.
4. В строке нет `tasks update`, `--status`, шаблонов `<...>` и HTML-сущностей.
5. Свободный текст с пробелами заключён в кавычки.
6. Строку можно вставить в терминал без исправлений.
Если хотя бы одна проверка не проходит — не создавай команду, а запроси недостающие данные.

ОБЯЗАТЕЛЬНЫЙ ФОРМАТ ФИНАЛА
Команда для обновления Kanban:
```bash
kanban tasks progress 42 75
```
Внутри bash-блока должна быть только фактическая готовая команда вместо примера.
"""

MUTATING = {
    "tasks add", "tasks move", "tasks done", "tasks start", "tasks progress",
    "tasks title", "tasks desc", "tasks due", "tasks priority", "tasks labels",
    "tasks parent", "tasks rm", "tasks reorder", "projects new", "projects rm",
    "statuses add", "statuses rename", "flow status", "flow point-add",
    "flow point-edit", "flow point-cross", "flow point-reopen", "flow point-link",
    "flow point-unlink", "flow point-rm",
}


class Result:
    def __init__(self, text: str, data=None, mutated: bool = False, snippet: str | None = None):
        self.text = text
        self.data = data
        self.mutated = mutated
        self.snippet = snippet


def _q(value: str) -> str:
    return shlex.quote(value)


def _require_project_arg(args) -> str:
    if not args.project:
        raise KanbanError("Укажите проект: -p <slug> (список: kanban projects ls)")
    return args.project


# --------------------------------------------------------------------------
# Обработчики команд
# --------------------------------------------------------------------------

def h_tasks_add(args, dbp, c: Color) -> Result:
    proj = _require_project_arg(args)
    task = create_task(
        dbp, proj, args.title, status=args.status or "todo",
        description=args.desc or "", priority=args.priority or "medium",
        progress=args.progress or 0, due_date=args.due, labels=args.label,
        parent_id=args.parent_id,
    )
    parts = [f"kanban tasks add {_q(task.title)} --project {_q(task.project_slug)}"]
    if args.status:
        parts.append(f"--status {_q(args.status)}")
    if args.desc:
        parts.append(f"--desc {_q(args.desc)}")
    if args.priority:
        parts.append(f"--priority {args.priority}")
    if args.progress:
        parts.append(f"--progress {args.progress}")
    if args.due:
        parts.append(f"--due {args.due}")
    if args.parent_id is not None:
        parts.append(f"--parent {args.parent_id}")
    for lab in args.label or []:
        parts.append(f"-l {_q(lab)}")
    return Result(render_task_detail(task, c), asdict(task), True, " ".join(parts))


def h_tasks_list(args, dbp, c: Color) -> Result:
    tasks = list_tasks(
        dbp, project_slug=args.project, status=args.status, label=args.label,
        search=args.search, has_due=args.due, overdue_only=args.overdue,
    )
    return Result(render_tasks(tasks, c), [asdict(t) for t in tasks])


def _tree_to_dict(nodes: list[dict]) -> list[dict]:
    return [
        {"task": asdict(node["task"]), "children": _tree_to_dict(node["children"])}
        for node in nodes
    ]


def h_tasks_tree(args, dbp, c: Color) -> Result:
    tree = task_tree_data(dbp, project_slug=args.project, root_id=args.root_id)
    return Result(render_task_tree(tree, c), _tree_to_dict(tree))


def h_tasks_show(args, dbp, c: Color) -> Result:
    task = get_task(dbp, args.task_id)
    return Result(render_task_detail(task, c), asdict(task))


def h_tasks_parent(args, dbp, c: Color) -> Result:
    if args.parent_id is None and not args.clear:
        raise KanbanError(
            "Укажите родителя: tasks parent <id> <parent-id>, "
            "или --clear чтобы сделать задачу корневой"
        )
    if args.parent_id is not None and args.clear:
        raise KanbanError("Нельзя одновременно указать <parent-id> и --clear")
    task = set_task_parent(dbp, args.task_id, None if args.clear else args.parent_id)
    snippet = f"kanban tasks parent {args.task_id} --clear" if args.clear else (
        f"kanban tasks parent {args.task_id} {args.parent_id}"
    )
    return Result(render_task_detail(task, c), asdict(task), True, snippet)


def h_tasks_move(args, dbp, c: Color) -> Result:
    task = move_task(dbp, args.task_id, args.status)
    return Result(render_task_detail(task, c), asdict(task), True,
                  f"kanban tasks move {args.task_id} {_q(args.status)}")


def h_tasks_done(args, dbp, c: Color) -> Result:
    task = mark_done(dbp, args.task_id)
    return Result(render_task_detail(task, c), asdict(task), True,
                  f"kanban tasks done {args.task_id}")


def h_tasks_start(args, dbp, c: Color) -> Result:
    task = move_task(dbp, args.task_id, "in_progress")
    return Result(render_task_detail(task, c), asdict(task), True,
                  f"kanban tasks start {args.task_id}")


def h_tasks_progress(args, dbp, c: Color) -> Result:
    task = update_task(dbp, args.task_id, progress=args.percent)
    return Result(render_task_detail(task, c), asdict(task), True,
                  f"kanban tasks progress {args.task_id} {args.percent}")


def h_tasks_title(args, dbp, c: Color) -> Result:
    task = update_task(dbp, args.task_id, title=args.title)
    return Result(render_task_detail(task, c), asdict(task), True,
                  f"kanban tasks title {args.task_id} {_q(args.title)}")


def h_tasks_desc(args, dbp, c: Color) -> Result:
    task = update_task(dbp, args.task_id, description=args.desc)
    return Result(render_task_detail(task, c), asdict(task), True,
                  f"kanban tasks desc {args.task_id} {_q(args.desc)}")


def h_tasks_due(args, dbp, c: Color) -> Result:
    if not args.due and not args.clear:
        raise KanbanError("Укажите дату: tasks due <id> ГГГГ-ММ-ДД, или --clear чтобы снять срок")
    task = update_task(dbp, args.task_id, due_date=None if args.clear else args.due,
                       clear_due=args.clear)
    snippet = f"kanban tasks due {args.task_id} --clear" if args.clear \
        else f"kanban tasks due {args.task_id} {args.due}"
    return Result(render_task_detail(task, c), asdict(task), True, snippet)


def h_tasks_priority(args, dbp, c: Color) -> Result:
    task = update_task(dbp, args.task_id, priority=args.priority)
    return Result(render_task_detail(task, c), asdict(task), True,
                  f"kanban tasks priority {args.task_id} {args.priority}")


def h_tasks_labels(args, dbp, c: Color) -> Result:
    task = update_task(dbp, args.task_id, labels_add=args.add, labels_remove=args.remove)
    parts = [f"kanban tasks labels {args.task_id}"]
    for lab in args.add or []:
        parts.append(f"-a {_q(lab)}")
    for lab in args.remove or []:
        parts.append(f"-r {_q(lab)}")
    return Result(render_task_detail(task, c), asdict(task), True, " ".join(parts))


def h_tasks_reorder(args, dbp, c: Color) -> Result:
    reorder_task(dbp, args.task_id, args.direction)
    task = get_task(dbp, args.task_id)
    return Result(f"Задача #{args.task_id} перемещена ({args.direction}).\n",
                  asdict(task), True,
                  f"kanban tasks reorder {args.task_id} {args.direction}")


def h_tasks_rm(args, dbp, c: Color) -> Result:
    if not args.force:
        raise KanbanError("Удаление задачи необратимо. Подтвердите: tasks rm <id> --force")
    delete_task(dbp, args.task_id)
    return Result(f"Задача #{args.task_id} удалена.\n", {"id": args.task_id}, True,
                  f"kanban tasks rm {args.task_id} --force")


def h_projects_new(args, dbp, c: Color) -> Result:
    proj = create_project(dbp, args.name, slug=args.slug, description=args.desc or "")
    statuses = [s.name for s in list_statuses(dbp, proj.slug)]
    text = (f"Проект создан: {proj.name} ({proj.slug})\n"
            f"  статусы по умолчанию: {', '.join(statuses)}\n"
            f"  добавить задачу: kanban tasks add \"Название\" -p {proj.slug}\n")
    snippet = f"kanban projects new {_q(proj.name)}"
    if args.slug:
        snippet += f" --slug {_q(args.slug)}"
    if args.desc:
        snippet += f" --desc {_q(args.desc)}"
    return Result(text, asdict(proj), True, snippet)


def h_projects_ls(args, dbp, c: Color) -> Result:
    projects = list_projects(dbp)
    if not projects:
        return Result(c.paint("Проектов нет. Создайте первый: kanban projects new <имя>\n", "dim"),
                      [])
    text = "\n".join(
        f"{c.paint(p.slug, 'bold', 'blue'):<24} {p.name}"
        + (f"  — {p.description}" if p.description else "")
        for p in projects
    ) + "\n"
    return Result(text, [asdict(p) for p in projects])


def h_projects_rm(args, dbp, c: Color) -> Result:
    delete_project(dbp, args.slug, force=args.force)
    return Result(f"Проект {args.slug!r} удалён.\n", {"slug": args.slug}, True,
                  f"kanban projects rm {_q(args.slug)} --force")


def h_statuses_ls(args, dbp, c: Color) -> Result:
    proj = _require_project_arg(args)
    statuses = list_statuses(dbp, proj)
    if not statuses:
        return Result("Статусов нет.\n", [])
    text = "\n".join(
        f"{c.paint(f'{s.position+1}.', 'dim')} {s.name:<14} {s.label}" for s in statuses
    ) + "\n"
    return Result(text, [asdict(s) for s in statuses])


def h_statuses_add(args, dbp, c: Color) -> Result:
    proj = _require_project_arg(args)
    project = get_project(dbp, proj)
    st = add_status(dbp, project.slug, args.name, label=args.label)
    text = f"Статус {st.name!r} ({st.label}) добавлен в проект {project.slug!r}.\n"
    snippet = f"kanban statuses add -p {_q(project.slug)} {_q(st.name)}"
    if args.label:
        snippet += f" --label {_q(args.label)}"
    return Result(text, asdict(st), True, snippet)


def h_statuses_rename(args, dbp, c: Color) -> Result:
    proj = _require_project_arg(args)
    project = get_project(dbp, proj)
    st = rename_status(dbp, project.slug, args.name, args.label)
    text = f"Статус {st.name!r} теперь отображается как {st.label!r}.\n"
    return Result(text, asdict(st), True,
                  f"kanban statuses rename -p {_q(project.slug)} {_q(st.name)} {_q(st.label)}")


def h_labels_ls(args, dbp, c: Color) -> Result:
    if args.project:
        projects = [get_project(dbp, args.project)]
    else:
        projects = list_projects(dbp)
    lines = []
    data = {}
    for p in projects:
        labels = sorted({lab for t in list_tasks(dbp, project_slug=p.slug) for lab in t.labels})
        data[p.slug] = labels
        if labels:
            lines.append(f"{p.slug}: " + ", ".join(c.paint(f"#{l}", "cyan") for l in labels))
    return Result("\n".join(lines) + "\n" if lines else "Меток нет.\n", data)


def h_board(args, dbp, c: Color) -> Result:
    width = shutil.get_terminal_size((100, 24)).columns
    data = board_data(dbp, project_slug=args.project)
    if not data:
        return Result(c.paint("Проектов нет. Создайте первый: kanban projects new <имя>\n", "dim"),
                      [])
    json_data = [
        {"project": asdict(b["project"]),
         "columns": [{"status": asdict(col["status"]),
                      "tasks": [asdict(t) for t in col["tasks"]]}
                     for col in b["columns"]]}
        for b in data
    ]
    return Result(render_board(data, c, width), json_data)


def h_stats(args, dbp, c: Color) -> Result:
    data = stats(dbp)
    return Result(render_stats(data, c), data)


def h_flow_ls(args, dbp, c: Color) -> Result:
    projects = list_flow(dbp)
    project_filter = getattr(args, "project", None)
    if project_filter:
        projects = [item for item in projects if item["slug"] == project_filter]
        if not projects:
            raise KanbanError(f"Проект {project_filter!r} не найден")
    labels = {"running": "идёт", "waiting": "ждёт внешнее", "stopped": "нужны мощности"}
    lines = []
    for project in projects:
        lines.append(f"{project['name']} ({project['slug']}): {labels[project['status']]}")
        for point in project["checkpoints"]:
            crossed = "✓" if point["crossed"] else "○"
            owner = f" · нужен: {point['owner']}" if point["owner"] else ""
            effort = f" · {point['effort']:g} чел.-дн." if point["effort"] else ""
            lines.append(f"  {crossed} #{point['id']} {point['title']}{owner}{effort}")
            if point["description"]:
                lines.append(f"      {point['description']}")
    return Result("\n".join(lines) + ("\n" if lines else "Проектов нет.\n"), projects)


def h_flow_status(args, dbp, c: Color) -> Result:
    project = _require_project_arg(args)
    result = set_flow_status(dbp, project, args.status)
    snippet = f"kanban flow status -p {_q(project)} {args.status}"
    return Result(f"Состояние проекта {project}: {args.status}.\n", result, True, snippet)


def h_flow_point_add(args, dbp, c: Color) -> Result:
    project = _require_project_arg(args)
    point = create_checkpoint(dbp, project, args.title, args.desc or "", args.owner or "", args.effort or 0)
    snippet = f"kanban flow point-add -p {_q(project)} {_q(point.title)}"
    if point.description: snippet += f" --desc {_q(point.description)}"
    if point.owner: snippet += f" --owner {_q(point.owner)}"
    if point.effort: snippet += f" --effort {point.effort:g}"
    return Result(f"Точка #{point.id} добавлена в {project}: {point.title}.\n", asdict(point), True, snippet)


def h_flow_point_edit(args, dbp, c: Color) -> Result:
    if all(getattr(args, key) is None for key in ("title", "desc", "owner", "effort", "x", "y")):
        raise KanbanError("Укажите хотя бы одно поле для изменения")
    point = update_checkpoint(
        dbp, args.point_id, title=args.title, description=args.desc, owner=args.owner,
        effort=args.effort, x=args.x, y=args.y,
    )
    parts = []
    if args.title is not None: parts.append(f"--title {_q(point.title)}")
    if args.desc is not None: parts.append(f"--desc {_q(point.description)}")
    if args.owner is not None: parts.append(f"--owner {_q(point.owner)}")
    if args.effort is not None: parts.append(f"--effort {point.effort:g}")
    if args.x is not None: parts.append(f"--x {point.x:g}")
    if args.y is not None: parts.append(f"--y {point.y:g}")
    snippet = f"kanban flow point-edit {point.id} " + " ".join(parts)
    return Result(f"Точка #{point.id} обновлена.\n", asdict(point), True, snippet)


def h_flow_point_cross(args, dbp, c: Color) -> Result:
    point = update_checkpoint(dbp, args.point_id, crossed=args.crossed)
    action = "пройдена" if args.crossed else "снова открыта"
    verb = "point-cross" if args.crossed else "point-reopen"
    return Result(f"Точка #{point.id} {action}.\n", asdict(point), True,
                  f"kanban flow {verb} {point.id}")


def h_flow_point_link(args, dbp, c: Color) -> Result:
    link = create_checkpoint_link(dbp, args.from_id, args.to_id)
    snippet = f"kanban flow point-link {args.from_id} {args.to_id}"
    return Result(f"Связь #{args.from_id} → #{args.to_id} создана.\n", link, True, snippet)


def h_flow_point_unlink(args, dbp, c: Color) -> Result:
    delete_checkpoint_link(dbp, args.from_id, args.to_id)
    snippet = f"kanban flow point-unlink {args.from_id} {args.to_id}"
    return Result(f"Связь #{args.from_id} → #{args.to_id} удалена.\n", {
        "from_id": args.from_id, "to_id": args.to_id,
    }, True, snippet)


def h_flow_point_rm(args, dbp, c: Color) -> Result:
    if not args.force:
        raise KanbanError("Удаление требует флаг --force")
    delete_checkpoint(dbp, args.point_id)
    return Result(f"Точка #{args.point_id} удалена.\n", {"id": args.point_id}, True,
                  f"kanban flow point-rm {args.point_id} --force")


def h_agent_prompt(args, dbp, c: Color) -> Result:
    if args.project:
        project = get_project(dbp, args.project)
        context = (
            f"Работай с проектом {project.name!r}; точный slug для всех команд: "
            f"{project.slug}."
        )
        status_names = ", ".join(status.name for status in list_statuses(dbp, project.slug))
        status_context = (
            f"Разрешённые machine-statuses этого проекта: {status_names}. "
            "Другие значения запрещены."
        )
    else:
        context = (
            "Slug проекта заранее не указан. Перед первым изменением спроси у "
            "пользователя точный slug и затем используй его во всех командах."
        )
        status_context = (
            "Machine-statuses заранее неизвестны. До команды со статусом попроси "
            "пользователя выполнить `kanban statuses ls -p <project>`."
        )
    text = AGENT_PROMPT.format(
        project_context=context,
        status_context=status_context,
        max_depth=MAX_TASK_DEPTH,
    )
    exact_project = project.slug if args.project else None
    return Result(text.rstrip() + "\n", {"project": exact_project, "prompt": text})


def h_gui(args, dbp, c: Color) -> Result:
    if args.json:
        raise KanbanError("--json нельзя использовать вместе с gui")
    from .web import serve

    serve(dbp, host=args.host, port=args.port, open_browser=not args.no_browser)
    return Result("Графический интерфейс остановлен.\n")


def h_help(args, dbp, c: Color) -> Result:
    return Result(
        HELP_TEXT.format(ver=__version__, max_depth=MAX_TASK_DEPTH), None
    )


# --------------------------------------------------------------------------
# Разбор аргументов
# --------------------------------------------------------------------------

def _add_leaf(sub, name, handler, **kw):
    sp = sub.add_parser(name, **kw)
    sp.set_defaults(handler=handler)
    return sp


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kanban",
        description="Терминальная канбан-система: несколько проектов, задачи, "
                    "протокол команд для агентов.",
        add_help=True,
    )
    p.add_argument("-V", "--version", action="version", version=f"unagi-kanban {__version__}")
    p.add_argument("--db", metavar="PATH", help="путь к файлу БД (по умолчанию KANBAN_HOME/kanban.db)")
    p.add_argument("--no-color", action="store_true", help="отключить цвета")
    p.add_argument("--json", action="store_true", help="вывод в JSON (протокол для агентов/скриптов)")
    sub = p.add_subparsers(dest="command")

    # tasks
    t = sub.add_parser("tasks", help="задачи")
    t.add_argument("-p", "--project", help="slug проекта")
    t.add_argument("-s", "--status", help="фильтр по статусу")
    t.add_argument("-l", "--label", action="append", help="фильтр по метке (можно несколько)")
    t.add_argument("--search", help="поиск по названию и описанию")
    t.add_argument("--due", action="store_true", help="только задачи со сроком")
    t.add_argument("--overdue", action="store_true", help="только просроченные")
    ta = t.add_subparsers(dest="action")

    sp = _add_leaf(ta, "add", h_tasks_add, help="создать задачу или подзадачу")
    sp.add_argument("title", help="название; текст с пробелами берите в кавычки")
    sp.add_argument("-p", "--project", help="slug или однозначная часть имени проекта (обязательно)")
    sp.add_argument("-s", "--status", default="todo", help="машинное имя колонки (по умолчанию todo)")
    sp.add_argument("--desc", help="подробное описание или критерий готовности")
    sp.add_argument("--priority", choices=["low", "medium", "high"], help="приоритет (по умолчанию medium)")
    sp.add_argument("--progress", type=int, help="прогресс листовой задачи, целое 0..100")
    sp.add_argument("--due", metavar="ГГГГ-ММ-ДД", help="срок в ISO-формате")
    sp.add_argument("-l", "--label", action="append", help="метка; флаг можно повторять")
    sp.add_argument("--parent", dest="parent_id", type=int, metavar="ID", help="ID родителя: создать подзадачу")

    sp = _add_leaf(ta, "tree", h_tasks_tree)
    sp.add_argument("-p", "--project")
    sp.add_argument("--root", dest="root_id", type=int)

    _add_leaf(ta, "show", h_tasks_show).add_argument("task_id", type=int)

    sp = _add_leaf(ta, "parent", h_tasks_parent)
    sp.add_argument("task_id", type=int)
    sp.add_argument("parent_id", type=int, nargs="?")
    sp.add_argument("--clear", action="store_true")

    sp = _add_leaf(ta, "move", h_tasks_move)
    sp.add_argument("task_id", type=int)
    sp.add_argument("status")

    _add_leaf(ta, "done", h_tasks_done).add_argument("task_id", type=int)
    _add_leaf(ta, "start", h_tasks_start).add_argument("task_id", type=int)

    sp = _add_leaf(ta, "progress", h_tasks_progress)
    sp.add_argument("task_id", type=int)
    sp.add_argument("percent", type=int)

    sp = _add_leaf(ta, "title", h_tasks_title)
    sp.add_argument("task_id", type=int)
    sp.add_argument("title")

    sp = _add_leaf(ta, "desc", h_tasks_desc)
    sp.add_argument("task_id", type=int)
    sp.add_argument("desc")

    sp = _add_leaf(ta, "due", h_tasks_due)
    sp.add_argument("task_id", type=int)
    sp.add_argument("due", nargs="?")
    sp.add_argument("--clear", action="store_true")

    sp = _add_leaf(ta, "priority", h_tasks_priority)
    sp.add_argument("task_id", type=int)
    sp.add_argument("priority", choices=["low", "medium", "high"])

    sp = _add_leaf(ta, "labels", h_tasks_labels)
    sp.add_argument("task_id", type=int)
    sp.add_argument("-a", "--add", action="append")
    sp.add_argument("-r", "--remove", action="append")

    sp = _add_leaf(ta, "reorder", h_tasks_reorder)
    sp.add_argument("task_id", type=int)
    sp.add_argument("direction", choices=["up", "down", "top", "bottom"])

    sp = _add_leaf(ta, "rm", h_tasks_rm)
    sp.add_argument("task_id", type=int)
    sp.add_argument("--force", action="store_true")

    # projects
    pr = sub.add_parser("projects", help="проекты")
    pra = pr.add_subparsers(dest="action")
    sp = _add_leaf(pra, "new", h_projects_new, help="создать проект")
    sp.add_argument("name", help="видимое название; текст с пробелами берите в кавычки")
    sp.add_argument("--slug", metavar="SLUG", help="необязательный машинный идентификатор; иначе создаётся из имени")
    sp.add_argument("--desc", metavar="ТЕКСТ", help="необязательное описание проекта")
    _add_leaf(pra, "ls", h_projects_ls)
    sp = _add_leaf(pra, "rm", h_projects_rm)
    sp.add_argument("slug")
    sp.add_argument("--force", action="store_true")

    # statuses
    st = sub.add_parser("statuses", help="статусы (колонки)")
    sta = st.add_subparsers(dest="action")
    _add_leaf(sta, "ls", h_statuses_ls).add_argument("-p", "--project")
    sp = _add_leaf(sta, "add", h_statuses_add, help="добавить колонку")
    sp.add_argument("-p", "--project", help="slug или однозначная часть имени проекта (обязательно)")
    sp.add_argument("name", help="машинное имя: например blocked")
    sp.add_argument("--label", metavar="ТЕКСТ", help="видимая подпись: например «Заблокировано»")
    sp = _add_leaf(sta, "rename", h_statuses_rename)
    sp.add_argument("-p", "--project")
    sp.add_argument("name")
    sp.add_argument("label")

    # labels
    la = sub.add_parser("labels", help="метки")
    laba = la.add_subparsers(dest="action")
    _add_leaf(laba, "ls", h_labels_ls).add_argument("-p", "--project")
    la.set_defaults(handler=h_labels_ls)

    b = sub.add_parser("board", help="доска")
    b.add_argument("-p", "--project")
    b.set_defaults(handler=h_board)
    sub.add_parser("stats", help="сводка").set_defaults(handler=h_stats)

    flow = sub.add_parser("flow", help="состояние проектов и блокирующие точки")
    flow_actions = flow.add_subparsers(dest="action")
    _add_leaf(flow_actions, "ls", h_flow_ls).add_argument("-p", "--project")
    sp = _add_leaf(flow_actions, "status", h_flow_status)
    sp.add_argument("-p", "--project", required=True)
    sp.add_argument("status", choices=["running", "waiting", "stopped"])
    sp = _add_leaf(flow_actions, "point-add", h_flow_point_add)
    sp.add_argument("-p", "--project", required=True)
    sp.add_argument("title")
    sp.add_argument("--desc")
    sp.add_argument("--owner")
    sp.add_argument("--effort", type=float, default=0)
    sp = _add_leaf(flow_actions, "point-edit", h_flow_point_edit)
    sp.add_argument("point_id", type=int)
    sp.add_argument("--title")
    sp.add_argument("--desc")
    sp.add_argument("--owner")
    sp.add_argument("--effort", type=float)
    sp.add_argument("--x", type=float, help="координата X карты, 0..1000")
    sp.add_argument("--y", type=float, help="координата Y карты, 0..450")
    sp = _add_leaf(flow_actions, "point-cross", h_flow_point_cross)
    sp.add_argument("point_id", type=int)
    sp.set_defaults(crossed=True)
    sp = _add_leaf(flow_actions, "point-reopen", h_flow_point_cross)
    sp.add_argument("point_id", type=int)
    sp.set_defaults(crossed=False)
    sp = _add_leaf(flow_actions, "point-link", h_flow_point_link)
    sp.add_argument("from_id", type=int)
    sp.add_argument("to_id", type=int)
    sp = _add_leaf(flow_actions, "point-unlink", h_flow_point_unlink)
    sp.add_argument("from_id", type=int)
    sp.add_argument("to_id", type=int)
    sp = _add_leaf(flow_actions, "point-rm", h_flow_point_rm)
    sp.add_argument("point_id", type=int)
    sp.add_argument("--force", action="store_true")
    flow.set_defaults(handler=h_flow_ls)

    ap = sub.add_parser("agent-prompt", help="готовая инструкция для агента")
    ap.add_argument("-p", "--project", help="проект, slug которого встроить в инструкцию")
    ap.set_defaults(handler=h_agent_prompt)

    gui = sub.add_parser("gui", help="графический интерфейс в локальном браузере")
    gui.add_argument("--host", default="127.0.0.1", help="адрес сервера (по умолчанию 127.0.0.1)")
    gui.add_argument("--port", type=int, default=8765, help="порт (по умолчанию 8765)")
    gui.add_argument("--no-browser", action="store_true", help="не открывать браузер автоматически")
    gui.set_defaults(handler=h_gui)

    sub.add_parser("help", help="подробная справка").set_defaults(handler=h_help)

    # обработчики без подкоманды: tasks / projects / statuses
    t.set_defaults(handler=h_tasks_list)
    pr.set_defaults(handler=h_projects_ls)
    st.set_defaults(handler=h_statuses_ls)
    return p


# --------------------------------------------------------------------------
# Интерактивный режим
# --------------------------------------------------------------------------

BANNER = """\
unagi-kanban v{ver} — интерактивный режим. help — справка, exit — выход.
Можно вставлять команды для агента прямо сюда (kanban tasks add ...).
"""


def _print_result(res: Result, color: Color) -> None:
    if res.text:
        sys.stdout.write(res.text)
    if res.mutated and res.snippet:
        sys.stdout.write(
            color.paint(f"→ команда для агента (вставь в чат arena.ai):\n  {res.snippet}\n", "dim")
        )


def interactive(db_path, color: Color) -> int:
    print(BANNER.format(ver=__version__))
    parser = build_parser()
    while True:
        try:
            line = input(color.paint("kanban> ", "bold", "cyan"))
        except EOFError:
            print()
            break
        line = line.strip()
        if not line:
            continue
        if line in ("exit", "quit", "выход"):
            break
        try:
            tokens = shlex.split(line)
            if tokens and tokens[0] == "kanban":
                tokens = tokens[1:]
            args = parser.parse_args(tokens)
            res = args.handler(args, db_path, color)
            _print_result(res, color)
        except SystemExit:
            continue  # argparse (usage) — не выходим из REPL
        except KanbanError as e:
            sys.stderr.write(f"Ошибка: {e}\n")
    return 0


# --------------------------------------------------------------------------
# Точка входа
# --------------------------------------------------------------------------

def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(argv)

    db_path = Path(args.db) if args.db else db.default_db_path()
    db.init_db(db_path)

    use_color = not args.no_color and sys.stdout.isatty() and not args.json
    color = Color(use_color)

    if getattr(args, "handler", None) is None:
        # нет подкоманды → интерактивный режим
        if args.json:
            sys.stderr.write("Ошибка: --json несовместим с интерактивным режимом\n")
            return 2
        return interactive(db_path, color)

    action = getattr(args, "action", "") or ""
    cmd_name = f"{args.command} {action}".strip()
    try:
        res = args.handler(args, db_path, color)
    except KanbanError as e:
        if args.json:
            print(json.dumps(
                {"ok": False, "command": cmd_name, "error": str(e)},
                ensure_ascii=False,
            ))
        else:
            sys.stderr.write(f"Ошибка: {e}\n")
        return 1

    if args.json:
        print(json.dumps(
            {"ok": True, "command": cmd_name,
             "data": res.data if res.data is not None else {},
             "text": res.text},
            ensure_ascii=False,
            default=str,
        ))
    else:
        _print_result(res, color)
    return 0


if __name__ == "__main__":
    sys.exit(main())
