import argparse
import ctypes
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from rich.console import Group
from rich.layout import Layout
from rich.live import Live
from rich.padding import Padding
from rich.rule import Rule
from rich.table import Table
from rich.text import Text


COPILOT_HOME = os.environ.get(
    "COPILOT_HOME", os.path.join(os.path.expanduser("~"), ".copilot")
)
STATE_FILE = os.path.join(COPILOT_HOME, "dashboard-state.json")
SESSION_STATE_DIR = os.path.join(COPILOT_HOME, "session-state")


class VerticalDivider:
    def __rich_console__(self, console, options):
        height = max(1, options.height or 1)
        yield Text("\n".join("│" for _ in range(height)), style="dim", justify="center")


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        data = {}
    except json.JSONDecodeError as error:
        raise ValueError(f"Dashboard state is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get("sessions"), dict):
        data["sessions"] = {}
    if not isinstance(data.get("aliases"), dict):
        data["aliases"] = {}
    if not isinstance(data.get("inboxes"), dict):
        data["inboxes"] = {}
    return data


def workspace_session(session_id):
    workspace_file = os.path.join(SESSION_STATE_DIR, session_id, "workspace.yaml")
    metadata = {}
    try:
        with open(workspace_file, "r", encoding="utf-8") as handle:
            for line in handle:
                key, separator, value = line.partition(":")
                if separator and key.strip() in {"id", "cwd", "name", "updated_at"}:
                    metadata[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        return None
    if metadata.get("id") != session_id:
        return None
    return {
        "sessionId": session_id,
        "sessionName": metadata.get("name"),
        "workingDirectory": metadata.get("cwd"),
        "updatedAt": metadata.get("updated_at"),
        "cli": "copilot",
        "currentTask": "",
        "todos": [],
        "backlog": [],
        "messages": [],
    }


def normalized_path(value):
    return os.path.normcase(os.path.normpath(os.path.expanduser(str(value or ""))))


def select_session(state, selector=None, working_directory=None):
    sessions = state["sessions"]
    if selector:
        wanted = str(selector).strip()
        session_id = next(
            (
                assigned_id
                for alias, assigned_id in state["aliases"].items()
                if str(alias).casefold() == wanted.casefold()
            ),
            wanted,
        )
        session = sessions.get(session_id)
        if isinstance(session, dict):
            return str(session_id), session
        workspace = workspace_session(str(session_id))
        if workspace:
            return str(session_id), workspace
        return None, {}

    cwd = normalized_path(working_directory or os.getcwd())
    matching = [
        (str(session_id), session)
        for session_id, session in sessions.items()
        if isinstance(session, dict)
        and normalized_path(session.get("workingDirectory") or session.get("cwd")) == cwd
    ]
    if matching:
        matching.sort(key=lambda item: str(item[1].get("updatedAt") or ""), reverse=True)
        return matching[0]

    workspace_matches = []
    try:
        with os.scandir(SESSION_STATE_DIR) as entries:
            for entry in entries:
                if not entry.is_dir():
                    continue
                metadata = workspace_session(entry.name)
                if metadata and normalized_path(metadata.get("workingDirectory")) == cwd:
                    session_id = metadata["sessionId"]
                    workspace_matches.append((session_id, sessions.get(session_id, metadata)))
    except OSError:
        pass
    if workspace_matches:
        workspace_matches.sort(
            key=lambda item: str(item[1].get("updatedAt") or ""), reverse=True
        )
        return workspace_matches[0]
    return None, {}

def session_alias(state, session_id, session):
    if session.get("alias"):
        return str(session["alias"])
    for alias, assigned_id in state["aliases"].items():
        if str(assigned_id).casefold() == str(session_id).casefold():
            return str(alias)
    return str(session.get("sessionName") or session_id or "-")


def session_cli(session):
    value = str(session.get("cli") or "copilot").casefold()
    if "claude" in value:
        return "Claude", "✳", "magenta"
    if "copilot" in value:
        return "Copilot", "●", "cyan"
    return str(session.get("cli") or "Other"), "◆", "dim"


def session_cli_label(session, label, selected):
    cli, icon, style = session_cli(session)
    alias_style = "bold" if selected else ""
    cli_label = [] if cli == "Copilot" else [(" ", style), (cli, style)]
    return Text.assemble(
        ("▶ ", "bold green") if selected else ("  ", "dim"),
        (icon, style),
        *cli_label,
        (" · ", "dim"),
        (label, alias_style),
    )


def format_time(value):
    if not value:
        return "-"
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.astimezone().strftime("%H:%M:%S")
    except (ValueError, OverflowError, OSError):
        return text[:19]


def is_pipe_listening(alias):
    if os.name != "nt":
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    wait_named_pipe = kernel32.WaitNamedPipeW
    wait_named_pipe.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong]
    wait_named_pipe.restype = ctypes.c_int
    available = wait_named_pipe(r"\\.\pipe\copilot-" + str(alias), 0)
    return bool(available) or ctypes.get_last_error() in {121, 231}


def running_sessions(state):
    sessions = state["sessions"]
    aliases = state["aliases"]
    if os.name != "nt":
        return [
            (str(session_id), session)
            for session_id, session in sessions.items()
            if isinstance(session, dict) and session.get("active") is True
        ]

    running_ids = {
        str(session_id)
        for alias, session_id in aliases.items()
        if is_pipe_listening(alias)
    }
    return [
        (str(session_id), session)
        for session_id, session in sessions.items()
        if isinstance(session, dict)
        and session.get("active") is True
        and (
            str(session_id) in running_ids
            or str(session.get("cli") or "").casefold() == "claude"
        )
    ]


def active_sessions_panel(state, selected_id):
    table = Table(
        expand=True,
        show_header=True,
        header_style="dim cyan",
        box=None,
        padding=(0, 1),
    )
    table.add_column("CLI / session")
    table.add_column("ID", width=8)
    table.add_column("Updated", width=10)
    table.add_column("Status", width=8)
    sessions = running_sessions(state)
    sessions.sort(key=lambda item: str(item[1].get("updatedAt") or ""), reverse=True)
    if not sessions:
        table.add_row("[dim]No active sessions[/dim]", "-", "-", "-")
    for session_id, session in sessions:
        label = session_alias(state, session_id, session)
        table.add_row(
            session_cli_label(session, label, session_id == selected_id),
            session_id[:6],
            format_time(session.get("updatedAt")),
            "[green]● active[/green]",
        )
    return Group(Rule("Sessions · ▶ this panel", style="cyan", align="center"), table)


def current_task_panel(session, label):
    task = str(session.get("currentTask") or "No task recorded yet.")
    return Group(
        Rule(f"Task · {label}", style="magenta", align="center"),
        Text(task, overflow="fold"),
    )


def visible_items(items, offset, max_rows, empty_message):
    if not items:
        return [Text(empty_message, style="dim")], 0, "0/0"

    max_rows = max(1, max_rows)
    last_offset = max(0, len(items) - max_rows)
    offset = min(max(0, int(offset)), last_offset)
    end = min(offset + max_rows, len(items))
    return items[offset:end], offset, f"{offset + 1}-{end}/{len(items)}"


def todo_list_rows(screen_height, sessions_height):
    remaining_height = max(3, screen_height - sessions_height - 3)
    todo_height = remaining_height * 3 // 5
    return max(1, todo_height - 2)


def todo_backlog_panel(session, scroll_state=None, visible_rows=10):
    if scroll_state is None:
        scroll_state = {"active": "todo", "todo_offset": 0, "backlog_offset": 0}
    active_list = scroll_state.get("active")
    if active_list not in {"todo", "backlog"}:
        active_list = "todo"

    todo_lines = []
    items = session.get("todos", [])
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                title = str(item.get("title") or "")
                done = bool(item.get("done"))
            else:
                title, done = str(item), False
            marker = ("✓", "green") if done else ("…", "yellow")
            todo_lines.append(
                Text.assemble(
                    (marker[0], marker[1]),
                    " ",
                    title,
                    overflow="ellipsis",
                    no_wrap=True,
                )
            )

    backlog_lines = []
    items = session.get("backlog", [])
    if isinstance(items, list):
        backlog_lines = [
            Text(str(item), overflow="ellipsis", no_wrap=True) for item in items
        ]

    todo_lines, scroll_state["todo_offset"], todo_range = visible_items(
        todo_lines,
        scroll_state.get("todo_offset", 0),
        visible_rows,
        "No todos",
    )
    backlog_lines, scroll_state["backlog_offset"], backlog_range = visible_items(
        backlog_lines,
        scroll_state.get("backlog_offset", 0),
        visible_rows,
        "No backlog items",
    )

    columns = Layout()
    columns.split_row(
        Layout(
            Group(
                Rule(
                    ("▶ " if active_list == "todo" else "")
                    + f"Todo · {todo_range}",
                    style="green",
                    align="center",
                ),
                *todo_lines,
            ),
            ratio=1,
        ),
        Layout(VerticalDivider(), size=3),
        Layout(
            Group(
                Rule(
                    ("▶ " if active_list == "backlog" else "")
                    + f"Backlog · {backlog_range}",
                    style="yellow",
                    align="center",
                ),
                *backlog_lines,
            ),
            ratio=1,
        ),
    )
    return Group(
        Text("Tab: switch list · ↑/↓: scroll · PgUp/PgDn: page", style="dim"),
        columns,
    )


def handle_panel_key(scroll_state, key):
    if key == "\t":
        scroll_state["active"] = (
            "backlog" if scroll_state.get("active") == "todo" else "todo"
        )
        return

    increments = {"up": -1, "down": 1, "page_up": -5, "page_down": 5}
    if key not in increments:
        return

    active_list = scroll_state.get("active", "todo")
    if active_list not in {"todo", "backlog"}:
        active_list = "todo"
    offset_key = f"{active_list}_offset"
    scroll_state[offset_key] = max(
        0, int(scroll_state.get(offset_key, 0)) + increments[key]
    )


def poll_panel_input(scroll_state):
    if os.name != "nt":
        return

    import msvcrt

    key_codes = {"H": "up", "P": "down", "I": "page_up", "Q": "page_down"}
    while msvcrt.kbhit():
        key = msvcrt.getwch()
        if key == "\t":
            handle_panel_key(scroll_state, key)
        elif key in {"\x00", "\xe0"}:
            code = msvcrt.getwch()
            if code in key_codes:
                handle_panel_key(scroll_state, key_codes[code])


def unread_inboxes(state):
    unread = []
    for target, messages in state["inboxes"].items():
        if not isinstance(messages, list):
            continue
        for message in messages:
            if isinstance(message, dict) and message.get("read") is False:
                unread.append((str(target), message))
    unread.sort(key=lambda item: str(item[1].get("createdAt") or ""), reverse=True)
    return unread


def messages_panel(session, state):
    messages = Table(
        expand=True,
        show_header=True,
        header_style="dim green",
        box=None,
        padding=(0, 0),
    )
    messages.add_column("Time", width=9)
    messages.add_column("Latest user message")
    history = session.get("messages", [])
    if not isinstance(history, list) or not history:
        messages.add_row("-", "[dim]No messages yet[/dim]")
    else:
        def sort_key(indexed_item):
            index, item = indexed_item
            timestamp = item.get("timestamp") if isinstance(item, dict) else None
            try:
                parsed = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed.astimezone(timezone.utc)
            except (TypeError, ValueError, OverflowError, OSError):
                return datetime.min.replace(tzinfo=timezone.utc) + timedelta(seconds=index)

        recent = sorted(enumerate(history), key=sort_key, reverse=True)[:10]
        for _, item in recent:
            if isinstance(item, dict):
                text = str(item.get("text") or "").replace("\n", " ").strip()
                timestamp = item.get("timestamp")
            else:
                text, timestamp = str(item), None
            messages.add_row(format_time(timestamp), text)

    inbox = Table(
        expand=True,
        show_header=True,
        header_style="dim yellow",
        box=None,
        padding=(0, 0),
    )
    inbox.add_column("Target / sender", width=17)
    inbox.add_column("Unread message")
    unread = unread_inboxes(state)
    if not unread:
        inbox.add_row("-", "[dim]No pending messages[/dim]")
    else:
        for target, item in unread[:20]:
            sender = item.get("fromAlias") or item.get("fromSessionId") or "?"
            inbox.add_row(f"{target} ← {sender}", str(item.get("message") or ""))
    columns = Layout()
    columns.split_row(
        Layout(
            Group(Rule("Recent Messages", style="green", align="center"), messages),
            ratio=1,
        ),
        Layout(VerticalDivider(), size=3),
        Layout(
            Group(Rule("Inbox", style="yellow", align="center"), inbox),
            ratio=1,
        ),
    )
    return columns


def make_layout(
    state, selector=None, working_directory=None, scroll_state=None, screen_height=24
):
    session_id, session = select_session(state, selector, working_directory)
    if not session_id:
        session_id = ""
        session = {}
    label = session_alias(state, session_id, session) if session_id else str(selector or "waiting for session")
    display_state = state
    if session_id and session_id not in state["sessions"]:
        display_state = dict(state)
        display_state["sessions"] = dict(state["sessions"])
        display_state["sessions"][session_id] = session
    session_count = len(running_sessions(display_state))
    sessions_height = max(4, session_count + 3)
    visible_rows = todo_list_rows(screen_height, sessions_height)
    if scroll_state is None:
        scroll_state = {"active": "todo", "todo_offset": 0, "backlog_offset": 0}
    layout = Layout()
    layout.split_column(
        Layout(
            active_sessions_panel(display_state, session_id),
            name="sessions",
            size=sessions_height,
        ),
        Layout(
            Padding(current_task_panel(session, label), (1, 0, 0, 0)),
            name="task",
            size=3,
        ),
        Layout(
            todo_backlog_panel(session, scroll_state, visible_rows),
            name="todos",
            ratio=3,
        ),
        Layout(
            Padding(messages_panel(session, state), (1, 0, 0, 0)),
            name="messages",
            ratio=2,
        ),
    )
    return layout


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Live multi-CLI session board.")
    parser.add_argument("--session", "--session-id", help="Select a session ID.")
    parser.add_argument("--alias", help="Select a session alias.")
    parser.add_argument("--cwd", default=os.getcwd(), help="Select a session by workspace.")
    parser.add_argument("--shutdown-file", help="Exit when this file appears.")
    args = parser.parse_args()
    selector = args.alias or args.session
    scroll_state = {"active": "todo", "todo_offset": 0, "backlog_offset": 0}
    with Live(refresh_per_second=2, screen=True) as live:
        while True:
            poll_panel_input(scroll_state)
            live.update(
                make_layout(
                    load_state(),
                    selector,
                    args.cwd,
                    scroll_state,
                    live.console.size.height,
                )
            )
            if args.shutdown_file and os.path.exists(args.shutdown_file):
                os.remove(args.shutdown_file)
                break
            time.sleep(0.5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
