# unagi-kanban

**English** | [Русский](README_ru.md)

A local-first kanban system for managing multiple projects from both the
terminal and a browser GUI. Projects, columns, tasks, nested subtasks, labels,
due dates, priorities, progress, project health, and blocker checkpoints are
stored in a single SQLite database.

The application has two interfaces over the same data layer:

- a CLI designed for both humans and AI agents;
- a local browser GUI for complete manual interaction.

Version 0.4.0 has no cloud server and no third-party Python runtime
dependencies. It requires Python 3.10 or newer. The user interface is in
Russian; command and machine identifiers are in English.

## Features

- Multiple projects in one local database.
- Per-project kanban columns with stable machine names and editable labels.
- Tasks with descriptions, labels, priorities, due dates, and progress.
- Nested subtasks up to five levels deep.
- Automatic parent progress roll-up from direct children.
- Terminal board, task tree, filters, search, and project statistics.
- Browser GUI with light and dark themes.
- Cross-project overview with active, completed, and overdue counts.
- Project Flow panel with a red/amber/green state, draggable blocker nodes,
  directed dependency arrows, owner/role, effort estimate, and crossed status.
- Responsive project frames with a user-adjustable one-to-four-column layout and fullscreen focus.
- Direct same-LAN access for Android/desktop browsers with automatic five-second refresh (no cloud service).
- Searchable project switcher and browser-local favorites.
- Project editing from the GUI, including name, description, and slug.
- Strict copy-paste command protocol for AI agents.
- Stable JSON output for scripts and future integrations.

## Installation

From the repository directory:

```bash
python3 -m pip install -e .
kanban --version
```

Expected output:

```text
unagi-kanban 0.4.0
```

Run without installation:

```bash
python3 -m unagi_kanban.cli board
```

## Quick start

```bash
kanban projects new "Client website" --slug client-site --desc "Product landing page"
kanban tasks add "Build the home page" -p client-site --priority high --due 2026-09-05 -l frontend
kanban tasks add "Connect the contact form" -p client-site -s in_progress --progress 40 -l backend
kanban board -p client-site
kanban gui
```

The GUI opens at `http://127.0.0.1:8765/`. Stop it with `Ctrl+C` in the
terminal.

## Project Flow panel and Android on the same LAN

Choose **Flow** in the GUI to see one frame per project. Set each project's
state to running (green), waiting for an external dependency (amber), or
stopped but resumable with more people (red). Add blocker checkpoints with a
description, owner/needed role, and person-day estimate; place nodes by
dragging them on the map and connect them with directed arrows (cycles are
rejected). Mark checkpoints crossed as work moves forward. The `−` / `+`
controls adjust one to four frames per row, and each frame can expand fullscreen. Projects can be hidden from this panel
without deleting their data; the hidden list persists in that browser and can
be restored from **Show hidden**.

For direct desktop-to-Android access on a trusted local Wi-Fi network, run the
SQLite host on the computer:

```bash
kanban gui --host 0.0.0.0 --port 8765 --no-browser
```

The CLI prints a LAN URL to open in the Android browser. Both devices connect
directly to the same local HTTP node, with no cloud relay; open tabs refresh
shared state every five seconds. The host is the single shared SQLite writer
(shared-node, not offline multi-master replication). This unauthenticated,
non-TLS mode is for trusted networks only and must not be exposed to the public
internet. See [the full implementation and reproduction guide](docs/PROJECT_FLOW_PANEL.md)
for the data model, agent API/CLI protocol, network limits, and tests.

Agent-facing examples:

```bash
kanban flow status -p client-site waiting
kanban flow point-add -p client-site "API credentials" --owner "Client PM" --effort 1.5
kanban flow point-cross 4
kanban flow point-link 4 5
kanban flow point-unlink 4 5
kanban --json flow ls -p client-site
```

## Data location

The SQLite database is created automatically at:

- `$KANBAN_HOME/kanban.db` when `KANBAN_HOME` is set;
- otherwise `~/.local/share/kanban/kanban.db`.

Use a different database for one command:

```bash
kanban --db /path/to/board.db board
```

Existing databases are upgraded in place when a schema migration is needed.
Project data is not stored inside the source directory by default.

## Command syntax notation

The notation in this document describes placeholders; do not type the angle or
square brackets literally.

| Notation | Meaning |
|---|---|
| `<value>` | required value |
| `[part]` | optional part |
| `a\|b\|c` | choose exactly one value |
| `-p` / `--project` | short and long forms of the same option |
| `[-l <label>]...` | the option may be repeated |

Quote text containing spaces:

```bash
kanban tasks add "A title with spaces" -p client-site
```

## Browser GUI

Start the local server and open the GUI:

```bash
kanban gui
```

The GUI supports:

- a summary overview across all projects;
- searchable project switching and favorites;
- project creation, editing, and deletion;
- column creation and display-label editing;
- task creation, editing, movement, ordering, and deletion;
- descriptions, due dates, priorities, progress, and labels;
- subtask creation and parent changes;
- board and expandable hierarchy views;
- task search;
- persistent light/dark theme selection.

Favorites and theme preference are stored in the current browser. Project and
task data remain in SQLite. Changing a project slug does not remove its tasks,
but future CLI commands and agent instructions must use the new slug.

Additional options:

```bash
kanban gui --port 9000
kanban gui --no-browser
kanban gui --host 0.0.0.0
```

The default host is `127.0.0.1`. The GUI has no authentication in this version;
do not expose `--host 0.0.0.0` to an untrusted network.

## Strict protocol for AI agents

Generate the complete instruction for a specific project:

```bash
kanban agent-prompt -p client-site
```

Copy the entire output and send it to the agent as one message. The generated
instruction contains the exact project slug and the current machine-status
names. It defines a **closed command grammar**: forms not explicitly listed are
forbidden.

Generate a generic version that asks for the project slug first:

```bash
kanban agent-prompt
```

### Important distinctions

- `kanban --json tasks -p client-site` is a valid **read** command, but it does
  not update state and must not be returned as the final update after completed
  work.
- Task IDs are positive decimal integers such as `7` or `42`. They are never
  UUIDs.
- `kanban tasks update` does not exist.
- Existing task status changes use `tasks move`, `tasks start`, or `tasks done`.
- Status values must exactly match the project's machine-status names. The
  standard review status is `review`, not `in-review`.
- Multiple commands use the literal shell operator `&&`, never the HTML text
  `&amp;&amp;`.
- An agent must ask for missing IDs instead of inventing them.

### Closed update grammar

Only these task mutations are supported:

```bash
kanban tasks add "Title" -p <project> [-s <status>] [--desc "Description"] [--priority low|medium|high] [--progress 0..100] [--due YYYY-MM-DD] [-l <label>] [--parent <integer-id>]
kanban tasks progress <integer-id> <0..100>
kanban tasks start <integer-id>
kanban tasks move <integer-id> <status>
kanban tasks done <integer-id>
kanban tasks title <integer-id> "New title"
kanban tasks desc <integer-id> "New description"
kanban tasks due <integer-id> YYYY-MM-DD
kanban tasks due <integer-id> --clear
kanban tasks priority <integer-id> low|medium|high
kanban tasks labels <integer-id> [-a <label>] [-r <label>]
kanban tasks parent <integer-id> <integer-parent-id>
kanban tasks parent <integer-id> --clear
kanban tasks reorder <integer-id> up|down|top|bottom
kanban tasks rm <integer-id> --force
```

Deletion is only appropriate after an explicit user request. For multiple
mutations, concatenate complete commands:

```bash
kanban tasks done 7 && kanban tasks start 8
```

When the agent does not know an existing task ID, it should ask the user to run:

```bash
kanban --json tasks -p client-site
```

The user then returns the output to the agent. This diagnostic read command is
not itself a state update.

## Projects

Create a project and its four default columns:

```bash
kanban projects new <name> [--slug <slug>] [--desc <text>]
```

Example:

```bash
kanban projects new "Client website" --slug client-site --desc "Landing page"
```

- `<name>` is the human-readable project name.
- `--slug` is an optional stable machine identifier used by commands. When
  omitted, it is generated from the name.
- `--desc` is an optional project description.

Default status flow:

```text
todo -> in_progress -> review -> done
```

Other project commands:

```bash
kanban projects ls
kanban projects rm <slug> --force
```

Project deletion removes all of its columns, tasks, and subtasks and therefore
requires `--force`.

A project may be referenced by exact slug or an unambiguous name/slug
substring. Ambiguous matches produce an explicit error.

## Columns and statuses

```bash
kanban statuses ls -p <project>
kanban statuses add -p <project> <name> [--label <display-label>]
kanban statuses rename -p <project> <name> <new-display-label>
```

Example:

```bash
kanban statuses add -p client-site blocked --label "Blocked"
```

`blocked` is the stable machine name used in commands. `Blocked` is the label
shown to the user. Machine names use lowercase Latin letters, digits, `_`, and
`-`, and must start with a letter.

## Creating tasks and subtasks

```bash
kanban tasks add <title> -p <project> \
  [-s <status>] [--desc <text>] [--priority low|medium|high] \
  [--progress <0..100>] [--due <YYYY-MM-DD>] \
  [-l <label>]... [--parent <integer-id>]
```

Options:

- `-p`, `--project`: target project; required.
- `-s`, `--status`: machine-status name; default `todo`.
- `--desc`: detailed description or acceptance criteria.
- `--priority`: `low`, `medium`, or `high`; default `medium`.
- `--progress`: integer from 0 to 100 for a leaf task; default `0`.
- `--due`: ISO date such as `2026-09-30`.
- `-l`, `--label`: repeatable task label.
- `--parent`: integer ID of a parent task in the same project.

## Task hierarchy and progress

A root task is level 1. Subtasks may be nested up to level 5.

```bash
kanban tasks add "Release" -p product
kanban tasks add "Verify the build" -p product --parent 17
kanban tasks add "Verify Windows" -p product --parent 18
kanban tasks tree -p product
kanban tasks tree --root 17
```

Change or remove a parent:

```bash
kanban tasks parent 19 22
kanban tasks parent 19 --clear
```

Hierarchy safeguards:

- parent and child must belong to the same project;
- a task cannot become its own parent or a child of its descendant;
- moving a subtree cannot make it deeper than five levels;
- deleting a parent deletes its entire subtree and requires `--force`.

A leaf task has manually controlled progress. Once a task has children, its
progress is the rounded average of its direct children's progress. Derived
values recursively propagate to the root. Parent and child statuses remain
independent.

`tasks progress` rejects parent tasks with children. Update their leaf tasks
instead. `tasks done` sets a leaf to `done` and 100%; for a parent, it changes
the status without overwriting derived progress.

## Viewing and filtering

```bash
kanban tasks
kanban tasks -p <project> [-s <status>] [-l <label>]... \
  [--search <text>] [--due] [--overdue]
kanban tasks tree [-p <project>] [--root <integer-id>]
kanban tasks show <integer-id>
kanban board [-p <project>]
kanban stats
kanban labels ls [-p <project>]
```

Repeated `-l` filters require all specified labels. `--due` keeps tasks with a
due date. `--overdue` keeps overdue tasks not in `done`. `--search` checks task
titles and descriptions.

## Updating tasks

```bash
kanban tasks move <id> <status>
kanban tasks start <id>
kanban tasks done <id>
kanban tasks progress <id> <0..100>
kanban tasks title <id> "New title"
kanban tasks desc <id> "New description"
kanban tasks due <id> 2026-09-30
kanban tasks due <id> --clear
kanban tasks priority <id> low|medium|high
kanban tasks labels <id> [-a <label>]... [-r <label>]...
kanban tasks parent <id> <parent-id>
kanban tasks parent <id> --clear
kanban tasks reorder <id> up|down|top|bottom
kanban tasks rm <id> --force
```

`up` and `down` move one position inside the current column. `top` and `bottom`
move to the start or end. Task deletion recursively removes descendants and
requires `--force`.

## Terminal shell

Run `kanban` without a subcommand to start the terminal command shell:

```text
kanban> tasks -p client-site
kanban> tasks tree -p client-site
kanban> kanban tasks done 42
kanban> exit
```

Both forms with and without the leading `kanban` are accepted inside the shell.

## JSON protocol

Place the global `--json` option immediately after `kanban`:

```bash
kanban --json tasks -p product
kanban --json tasks tree -p product
kanban --json tasks show 42
kanban --json tasks progress 42 75
```

Success:

```json
{"ok": true, "command": "tasks show", "data": {}, "text": "..."}
```

Domain error with exit code 1:

```json
{"ok": false, "command": "tasks show", "error": "Задача #42 не найдена..."}
```

Human-facing `text` remains Russian. Structured field names and command names
are stable English identifiers. Task JSON includes `parent_id`, `depth`, and
`child_count`. `tasks tree` returns nested `{ "task": ..., "children": [...] }`
nodes.

## Source layout

```text
unagi_kanban/
  db.py              SQLite schema and migrations
  repo.py            business logic, validation, and task hierarchy
  render.py          terminal rendering
  cli.py             commands, JSON protocol, agent prompt, and terminal shell
  web.py             local HTTP API for the GUI
  web/index.html     self-contained HTML/CSS/JavaScript interface

tests/
  test_repo.py       data-layer tests
  test_cli.py        CLI and JSON protocol tests
  test_web.py        local HTTP API and GUI asset tests
```

Both CLI and GUI call `repo.py`; the GUI does not execute shell commands. This
keeps validation in one layer and leaves a clean boundary for future servers,
bots, providers, user hierarchies, and access control.

## Development checks

```bash
python3 -m py_compile unagi_kanban/*.py tests/*.py
python3 -m unittest discover -s tests
```

The project intentionally uses Python's standard library for its runtime.

## License

[MIT License](LICENSE). Copyright (c) 2026 bernkastel5.
