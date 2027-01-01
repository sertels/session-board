import argparse
import ctypes
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from rich import box
from rich.console import Group
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text


COPILOT_HOME = os.environ.get(
    "COPILOT_HOME", os.path.join(os.path.expanduser("~"), ".copilot")
)
STATE_FILE = os.path.join(COPILOT_HOME, "dashboard-state.json")
SESSION_STATE_DIR = os.path.join(COPILOT_HOME, "session-state")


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
        and str(session_id) in running_ids
    ]


def active_sessions_panel(state, selected_id):
    table = Table(
        expand=True,
        show_header=True,
        header_style="dim cyan",
        box=None,
        padding=(0, 1),
    )
    table.add_column("Alias / oturum")
    table.add_column("ID", width=8)
    table.add_column("Güncelleme", width=10)
    table.add_column("Durum", width=8)
    sessions = running_sessions(state)
    sessions.sort(key=lambda item: str(item[1].get("updatedAt") or ""), reverse=True)
    if not sessions:
        table.add_row("[dim]Kayıtlı oturum yok[/dim]", "-", "-", "-")
    for session_id, session in sessions:
        label = session_alias(state, session_id, session)
        table.add_row(
            f"[bold]{label}[/bold]" if session_id == selected_id else label,
            session_id[:6],
            format_time(session.get("updatedAt")),
            "[green]● aktif[/green]",
        )
    return Panel(
        table,
        title="[bold cyan]1  Oturumlar[/bold cyan]",
        border_style="cyan",
        box=box.SIMPLE_HEAD,
        padding=(0, 1),
    )


def current_task_panel(session, label):
    task = str(session.get("currentTask") or "Henüz görev kaydedilmedi.")
    return Panel(
        Text(task, overflow="fold"),
        title=f"[bold magenta]2  Görev · {label}[/bold magenta]",
        border_style="magenta",
        box=box.SIMPLE_HEAD,
        padding=(0, 1),
    )


def todo_backlog_panel(session):
    todos = Table(
        expand=True,
        show_header=True,
        header_style="dim green",
        box=None,
        padding=(0, 1),
    )
    todos.add_column("Durum", width=8)
    todos.add_column("Todo")
    items = session.get("todos", [])
    if not isinstance(items, list) or not items:
        todos.add_row("-", "[dim]Todo yok[/dim]")
    else:
        for item in items:
            if isinstance(item, dict):
                title = str(item.get("title") or "")
                done = bool(item.get("done"))
            else:
                title, done = str(item), False
            todos.add_row("[green]✓[/green]" if done else "[yellow]…[/yellow]", title)

    backlog = Table(expand=True, show_header=False, box=None, padding=(0, 1))
    backlog.add_column("Backlog")
    items = session.get("backlog", [])
    if not isinstance(items, list) or not items:
        backlog.add_row("[dim]Backlog boş[/dim]")
    else:
        for item in items:
            backlog.add_row(str(item))

    columns = Layout()
    columns.split_row(
        Layout(
            Group(Text("Todo", style="bold green"), todos),
            ratio=1,
        ),
        Layout(
            Group(Text("Backlog", style="bold yellow"), backlog),
            ratio=1,
        ),
    )
    return Panel(
        columns,
        title="[bold yellow]3  Todo / Backlog[/bold yellow]",
        border_style="yellow",
        box=box.SIMPLE_HEAD,
        padding=(0, 1),
    )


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
        padding=(0, 1),
    )
    messages.add_column("Saat", width=10)
    messages.add_column("Son kullanıcı mesajları")
    history = session.get("messages", [])
    if not isinstance(history, list) or not history:
        messages.add_row("-", "[dim]Henüz mesaj yok[/dim]")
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
        padding=(0, 1),
    )
    inbox.add_column("Hedef / gönderen", width=16)
    inbox.add_column("Okunmamış mesaj")
    unread = unread_inboxes(state)
    if not unread:
        inbox.add_row("-", "[dim]Bekleyen mesaj yok[/dim]")
    else:
        for target, item in unread[:20]:
            sender = item.get("fromAlias") or item.get("fromSessionId") or "?"
            inbox.add_row(f"{target} ← {sender}", str(item.get("message") or ""))
    columns = Layout()
    columns.split_row(
        Layout(
            Group(Text("Son Mesajlar", style="bold green"), messages),
            ratio=1,
        ),
        Layout(
            Group(Text("Inbox", style="bold yellow"), inbox),
            ratio=1,
        ),
    )
    return Panel(
        columns,
        title="[bold green]4  Mesajlar / Inbox[/bold green]",
        border_style="green",
        box=box.SIMPLE_HEAD,
        padding=(0, 1),
    )


def make_layout(state, selector=None, working_directory=None):
    session_id, session = select_session(state, selector, working_directory)
    if not session_id:
        session_id = ""
        session = {}
    label = session_alias(state, session_id, session) if session_id else str(selector or "eşleşme bekleniyor")
    display_state = state
    if session_id and session_id not in state["sessions"]:
        display_state = dict(state)
        display_state["sessions"] = dict(state["sessions"])
        display_state["sessions"][session_id] = session
    session_count = len(running_sessions(display_state))
    sessions_height = max(4, session_count + 3)
    layout = Layout()
    layout.split_column(
        Layout(
            active_sessions_panel(display_state, session_id),
            name="sessions",
            size=sessions_height,
        ),
        Layout(current_task_panel(session, label), name="task", size=3),
        Layout(todo_backlog_panel(session), name="todos", ratio=2),
        Layout(messages_panel(session, state), name="messages", ratio=3),
    )
    return layout


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Live Copilot session board.")
    parser.add_argument("--session", "--session-id", help="Select a session ID.")
    parser.add_argument("--alias", help="Select a session alias.")
    parser.add_argument("--cwd", default=os.getcwd(), help="Select a session by workspace.")
    parser.add_argument("--shutdown-file", help="Exit when this file appears.")
    args = parser.parse_args()
    selector = args.alias or args.session
    with Live(refresh_per_second=2, screen=True) as live:
        while True:
            live.update(make_layout(load_state(), selector, args.cwd))
            if args.shutdown_file and os.path.exists(args.shutdown_file):
                os.remove(args.shutdown_file)
                break
            time.sleep(0.5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
