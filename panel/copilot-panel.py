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
TODO_BACKLOG_STACK_WIDTH = 100


class VerticalDivider:
    def __rich_console__(self, console, options):
        height = max(1, options.height or 1)
        yield Text("\n".join("│" for _ in range(height)), style="dim", justify="center")


class ScrollableText:
    def __init__(self, text, offset=0):
        self.text = str(text or "")
        self.offset = max(0, int(offset))

    def __rich_console__(self, console, options):
        width = max(1, options.max_width)
        lines = Text(self.text, overflow="fold").wrap(console, width)
        height = max(1, options.height or len(lines))
        last_offset = max(0, len(lines) - height)
        start = min(self.offset, last_offset)
        visible = lines[start : start + height]
        yield Text("\n").join(visible)


def load_state():
    data = None
    read_error = None
    for _ in range(10):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            read_error = None
            break
        except FileNotFoundError:
            data = {}
            break
        except json.JSONDecodeError as error:
            raise ValueError(f"Dashboard state is not valid JSON: {error}") from error
        except OSError as error:
            # Windows can briefly deny read access while the state file is replaced.
            read_error = error
            time.sleep(0.15)
    if read_error is not None:
        raise read_error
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


CLAUDE_ORANGE = "#d97757"


def session_cli(session):
    value = str(session.get("cli") or "copilot").casefold()
    if "claude" in value:
        return "Claude", "✳", CLAUDE_ORANGE
    if "copilot" in value:
        return "Copilot", "●", "cyan"
    return str(session.get("cli") or "Other"), "◆", "dim"


def session_cli_label(session, label, selected):
    _cli, icon, style = session_cli(session)
    alias_style = "bold" if selected else ""
    return Text.assemble(
        ("▶ ", "bold green") if selected else ("  ", "dim"),
        (icon, style),
        (" ", style),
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
    table.add_column("Session")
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


def todo_rows(session):
    rows = []
    items = session.get("todos", [])
    if not isinstance(items, list):
        return rows
    for item in items:
        if isinstance(item, dict):
            if item.get("done"):
                # Completed work is auto-cleaned from the panel.
                continue
            title = str(item.get("title") or "")
            description = str(item.get("description") or "")
            details = title
            if description and description != title:
                details = f"{title}\n\n{description}" if title else description
            item_id = str(item.get("id") or "")
        else:
            title = details = str(item)
            item_id = ""
        metadata = "Pending"
        if item_id:
            metadata = f"[{item_id}] · {metadata}"
        rows.append(
            {
                "summary": (f"[{item_id}] " if item_id else "") + f"… {title}",
                "details": details,
                "metadata": metadata,
            }
        )
    return rows


def todo_done_count(session):
    return sum(
        1
        for item in session.get("todos") or []
        if isinstance(item, dict) and item.get("done")
    )


def backlog_rows(session):
    rows = []
    items = session.get("backlog", [])
    if not isinstance(items, list):
        return rows
    for item in items:
        if isinstance(item, dict):
            title = str(item.get("title") or "")
            description = str(item.get("description") or "")
            details = title
            if description and description != title:
                details = f"{title}\n\n{description}" if title else description
            item_id = str(item.get("id") or "")
            metadata = f"[{item_id}]" if item_id else "Backlog"
        else:
            title = details = str(item)
            item_id = ""
            metadata = "Backlog"
        rows.append(
            {
                "summary": f"[{item_id}] {title}" if item_id else title,
                "details": details,
                "metadata": metadata,
            }
        )
    return rows


def recent_message_rows(session):
    history = session.get("messages", [])
    if not isinstance(history, list):
        return []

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
    rows = []
    for _, item in recent:
        if isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            timestamp = item.get("timestamp")
        else:
            text, timestamp = str(item), None
        rows.append(
            {
                "summary": text.replace("\n", " "),
                "details": text,
                "metadata": f"Time: {format_time(timestamp)}",
                "time": format_time(timestamp),
            }
        )
    return rows


def inbox_rows(state):
    rows = []
    for target, item in unread_inboxes(state)[:20]:
        sender = str(item.get("fromAlias") or item.get("fromSessionId") or "?")
        text = str(item.get("message") or "")
        summary = text.replace("\n", " ")
        rows.append(
            {
                "summary": f"{target} ← {sender}: {summary}",
                "details": text,
                "metadata": (
                    f"To: {target} · From: {sender} · "
                    f"Received: {format_time(item.get('createdAt'))}"
                ),
                "sender": sender,
                "target": target,
                "message": text,
            }
        )
    return rows


def panel_rows(session, state, list_name):
    if list_name == "todo":
        return todo_rows(session)
    if list_name == "backlog":
        return backlog_rows(session)
    if list_name == "messages":
        return recent_message_rows(session)
    if list_name == "inbox":
        return inbox_rows(state)
    return []


PANEL_LISTS = ("todo", "backlog", "messages", "inbox")


def selected_row(session, state, scroll_state):
    active = scroll_state.get("active", "todo")
    rows = panel_rows(session, state, active)
    index = min(
        max(0, int(scroll_state.get(f"{active}_selected", 0))),
        max(0, len(rows) - 1),
    )
    return active, rows[index] if rows else None


def details_panel(session, state, scroll_state):
    active, row = selected_row(session, state, scroll_state)
    if not row:
        return Group(
            Rule("Details", style="cyan", align="center"),
            Text("No item selected.", style="dim"),
            Text("Esc: back to board", style="dim"),
        )

    label = {
        "todo": "Todo",
        "backlog": "Backlog",
        "messages": "Recent Message",
        "inbox": "Inbox Message",
    }.get(active, "Details")
    layout = Layout()
    layout.split_column(
        Layout(
            Group(
                Rule(f"{label} Details", style="cyan", align="center"),
                Text(row.get("metadata", ""), style="dim"),
            ),
            size=3,
        ),
        Layout(
            ScrollableText(
                row.get("details", ""), scroll_state.get("detail_offset", 0)
            ),
            name="detail-body",
            ratio=1,
        ),
        Layout(
            Text("↑/↓: scroll · PgUp/PgDn: page · Esc: back to board", style="dim"),
            size=1,
        ),
    )
    return layout


def todo_list_rows(screen_height, sessions_height):
    remaining_height = max(3, screen_height - sessions_height - 3)
    todo_height = remaining_height * 3 // 5
    return max(1, todo_height - 2)


def list_pairs_are_stacked(screen_width, layout_mode):
    if layout_mode == "stacked":
        return True
    if layout_mode == "columns":
        return False
    return screen_width < TODO_BACKLOG_STACK_WIDTH


def paired_list_rows(visible_rows, stacked):
    if stacked:
        return max(1, (visible_rows - 1) // 2)
    return visible_rows


def todo_backlog_panel(
    session,
    scroll_state=None,
    visible_rows=10,
    screen_width=120,
    layout_mode="auto",
):
    if scroll_state is None:
        scroll_state = {"active": "todo"}
    active_list = scroll_state.get("active")
    if active_list not in PANEL_LISTS:
        active_list = "todo"
    stacked = list_pairs_are_stacked(screen_width, layout_mode)
    list_visible_rows = paired_list_rows(visible_rows, stacked)

    todo_lines, scroll_state["todo_offset"], todo_range = visible_items(
        todo_rows(session),
        scroll_state.get("todo_offset", 0),
        list_visible_rows,
        "No todos",
    )
    backlog_lines, scroll_state["backlog_offset"], backlog_range = visible_items(
        backlog_rows(session),
        scroll_state.get("backlog_offset", 0),
        list_visible_rows,
        "No backlog items",
    )

    def render_rows(items, list_name, offset):
        if not items or not isinstance(items[0], dict):
            return items
        rendered = []
        selected = int(scroll_state.get(f"{list_name}_selected", 0))
        for index, item in enumerate(items, start=offset):
            line = Text(item["summary"], overflow="ellipsis", no_wrap=True)
            if index == selected and active_list == list_name:
                line.stylize("reverse")
            rendered.append(line)
        if not rendered:
            return items
        return rendered

    todo_lines = render_rows(
        todo_lines, "todo", scroll_state.get("todo_offset", 0)
    )
    backlog_lines = render_rows(
        backlog_lines, "backlog", scroll_state.get("backlog_offset", 0)
    )

    instructions = Text(
        "Tab: next list · ↑/↓: select · PgUp/PgDn: move 5 · Enter: details",
        style="dim",
    )
    done_count = todo_done_count(session)
    todo_heading = Rule(
        ("▶ " if active_list == "todo" else "")
        + f"Todo · {todo_range}"
        + (f" · {done_count} done" if done_count else ""),
        style="green",
        align="center",
    )
    backlog_heading = Rule(
        ("▶ " if active_list == "backlog" else "")
        + f"Backlog · {backlog_range}",
        style="yellow",
        align="center",
    )
    if stacked:
        return Group(
            instructions,
            todo_heading,
            *todo_lines,
            backlog_heading,
            *backlog_lines,
        )

    todo_layout = Layout(
        Group(
            todo_heading,
            *todo_lines,
        ),
        ratio=1,
    )
    backlog_layout = Layout(
        Group(backlog_heading, *backlog_lines),
        ratio=1,
    )
    columns = Layout()
    columns.split_row(
        todo_layout,
        Layout(VerticalDivider(), size=3),
        backlog_layout,
    )
    return Group(
        instructions,
        columns,
    )


def handle_panel_key(scroll_state, key, item_counts=None, viewports=None):
    if item_counts is None:
        item_counts = scroll_state.get("item_counts", {})
    if viewports is None:
        viewports = scroll_state.get("viewports", {})

    if key == "\t":
        current = scroll_state.get("active", "todo")
        index = PANEL_LISTS.index(current) if current in PANEL_LISTS else 0
        scroll_state["active"] = PANEL_LISTS[(index + 1) % len(PANEL_LISTS)]
        scroll_state["detail_open"] = False
        return

    if key in {"enter", "\r", "\n"}:
        scroll_state["detail_open"] = not scroll_state.get("detail_open", False)
        scroll_state["detail_offset"] = 0
        return

    if key in {"escape", "\x1b"}:
        scroll_state["detail_open"] = False
        scroll_state["detail_offset"] = 0
        return

    increments = {"up": -1, "down": 1, "page_up": -5, "page_down": 5}
    if key not in increments:
        return

    if scroll_state.get("detail_open", False):
        scroll_state["detail_offset"] = max(
            0, int(scroll_state.get("detail_offset", 0)) + increments[key]
        )
        return

    active_list = scroll_state.get("active", "todo")
    if active_list not in PANEL_LISTS:
        active_list = "todo"
    item_count = max(0, int(item_counts.get(active_list, 0)))
    if not item_count:
        scroll_state[f"{active_list}_selected"] = 0
        scroll_state[f"{active_list}_offset"] = 0
        return

    selected_key = f"{active_list}_selected"
    selected = min(
        max(
            0,
            int(scroll_state.get(selected_key, scroll_state.get(f"{active_list}_offset", 0)))
            + increments[key],
        ),
        item_count - 1,
    )
    scroll_state[selected_key] = selected
    offset_key = f"{active_list}_offset"
    offset = max(0, int(scroll_state.get(offset_key, 0)))
    viewport = max(1, int(viewports.get(active_list, 1)))
    if selected < offset:
        offset = selected
    elif selected >= offset + viewport:
        offset = selected - viewport + 1
    scroll_state[offset_key] = offset


def poll_panel_input(scroll_state, item_counts=None, viewports=None):
    if os.name != "nt":
        return False

    import msvcrt

    previous_state = scroll_state.copy()
    key_codes = {"H": "up", "P": "down", "I": "page_up", "Q": "page_down"}
    while msvcrt.kbhit():
        key = msvcrt.getwch()
        if key in {"\t", "\r", "\n", "\x1b"}:
            handle_panel_key(scroll_state, key, item_counts, viewports)
        elif key in {"\x00", "\xe0"}:
            code = msvcrt.getwch()
            if code in key_codes:
                handle_panel_key(
                    scroll_state, key_codes[code], item_counts, viewports
                )
    return scroll_state != previous_state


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


def messages_panel(session, state, scroll_state, visible_rows, stacked=False):
    messages = Table(
        expand=True,
        show_header=not stacked,
        header_style="dim green",
        box=None,
        padding=(0, 0),
    )
    messages.add_column("Time", width=9)
    messages.add_column("Latest user message")
    message_items, scroll_state["messages_offset"], message_range = visible_items(
        recent_message_rows(session),
        scroll_state.get("messages_offset", 0),
        paired_list_rows(visible_rows, stacked),
        "No messages yet",
    )
    if not message_items or not isinstance(message_items[0], dict):
        messages.add_row("-", "[dim]No messages yet[/dim]")
    else:
        selected = int(scroll_state.get("messages_selected", 0))
        for index, item in enumerate(
            message_items, start=scroll_state["messages_offset"]
        ):
            messages.add_row(
                item["time"],
                Text(item["summary"], overflow="ellipsis", no_wrap=True),
                style=(
                    "reverse"
                    if scroll_state.get("active") == "messages" and index == selected
                    else None
                ),
            )

    inbox = Table(
        expand=True,
        show_header=not stacked,
        header_style="dim yellow",
        box=None,
        padding=(0, 0),
    )
    inbox.add_column("Target / sender", width=17)
    inbox.add_column("Unread message")
    inbox_items, scroll_state["inbox_offset"], inbox_range = visible_items(
        inbox_rows(state),
        scroll_state.get("inbox_offset", 0),
        paired_list_rows(visible_rows, stacked),
        "No pending messages",
    )
    if not inbox_items or not isinstance(inbox_items[0], dict):
        inbox.add_row("-", "[dim]No pending messages[/dim]")
    else:
        selected = int(scroll_state.get("inbox_selected", 0))
        for index, item in enumerate(inbox_items, start=scroll_state["inbox_offset"]):
            inbox.add_row(
                f"{item['target']} ← {item['sender']}",
                Text(item["message"].replace("\n", " "), overflow="ellipsis", no_wrap=True),
                style=(
                    "reverse"
                    if scroll_state.get("active") == "inbox" and index == selected
                    else None
                ),
            )
    messages_heading = Rule(
        ("▶ " if scroll_state.get("active") == "messages" else "")
        + f"Recent Messages · {message_range}",
        style="green",
        align="center",
    )
    inbox_heading = Rule(
        ("▶ " if scroll_state.get("active") == "inbox" else "")
        + f"Inbox · {inbox_range}",
        style="yellow",
        align="center",
    )
    if stacked:
        return Group(messages_heading, messages, inbox_heading, inbox)

    columns = Layout()
    columns.split_row(
        Layout(
            Group(messages_heading, messages),
            ratio=1,
        ),
        Layout(VerticalDivider(), size=3),
        Layout(
            Group(inbox_heading, inbox),
            ratio=1,
        ),
    )
    return columns


def make_layout(
    state,
    selector=None,
    working_directory=None,
    scroll_state=None,
    screen_height=24,
    screen_width=120,
    list_layout="auto",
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
        scroll_state = {"active": "todo"}
    if scroll_state.get("active") not in PANEL_LISTS:
        scroll_state["active"] = "todo"
    stacked_pairs = list_pairs_are_stacked(screen_width, list_layout)
    remaining_height = max(3, screen_height - sessions_height - 3)
    message_visible_rows = max(1, remaining_height * 2 // 5 - 2)
    viewports = {
        "todo": paired_list_rows(visible_rows, stacked_pairs),
        "backlog": paired_list_rows(visible_rows, stacked_pairs),
        "messages": paired_list_rows(message_visible_rows, stacked_pairs),
        "inbox": paired_list_rows(message_visible_rows, stacked_pairs),
    }
    rows_by_list = {
        "todo": todo_rows(session),
        "backlog": backlog_rows(session),
        "messages": recent_message_rows(session),
        "inbox": inbox_rows(state),
    }
    scroll_state["item_counts"] = {
        name: len(rows) for name, rows in rows_by_list.items()
    }
    scroll_state["viewports"] = viewports
    for name, rows in rows_by_list.items():
        selected_key = f"{name}_selected"
        offset_key = f"{name}_offset"
        count = len(rows)
        if count:
            selected = min(max(0, int(scroll_state.get(selected_key, 0))), count - 1)
            offset = max(0, int(scroll_state.get(offset_key, 0)))
            if selected < offset:
                offset = selected
            elif selected >= offset + viewports[name]:
                offset = selected - viewports[name] + 1
            scroll_state[selected_key] = selected
            scroll_state[offset_key] = offset
        else:
            scroll_state[selected_key] = 0
            scroll_state[offset_key] = 0

    if scroll_state.get("detail_open"):
        if selected_row(session, state, scroll_state)[1]:
            return details_panel(session, state, scroll_state)
        scroll_state["detail_open"] = False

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
            todo_backlog_panel(
                session,
                scroll_state,
                visible_rows,
                screen_width,
                list_layout,
            ),
            name="todos",
            ratio=3,
        ),
        Layout(
            Padding(
                messages_panel(
                    session,
                    state,
                    scroll_state,
                    message_visible_rows,
                    stacked_pairs,
                ),
                (1, 0, 0, 0),
            ),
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
    parser.add_argument(
        "--list-layout",
        "--todo-backlog-layout",
        dest="list_layout",
        choices=("auto", "stacked", "columns"),
        default="auto",
        help="Arrange Todo/Backlog and Messages/Inbox automatically, vertically, or side by side.",
    )
    parser.add_argument("--shutdown-file", help="Exit when this file appears.")
    args = parser.parse_args()
    selector = args.alias or args.session
    scroll_state = {"active": "todo"}
    state_refresh_interval = 0.5
    input_poll_interval = 0.05
    state = load_state()
    with Live(refresh_per_second=20, screen=True, auto_refresh=False) as live:
        layout = make_layout(
            state,
            selector,
            args.cwd,
            scroll_state,
            live.console.size.height,
            live.console.size.width,
            args.list_layout,
        )
        live.update(layout, refresh=True)
        last_state_refresh = time.monotonic()
        while True:
            input_changed = poll_panel_input(
                scroll_state,
                scroll_state.get("item_counts"),
                scroll_state.get("viewports"),
            )
            now = time.monotonic()
            state_changed = now - last_state_refresh >= state_refresh_interval
            if state_changed:
                last_state_refresh = now
                try:
                    state = load_state()
                except OSError:
                    pass
            if input_changed or state_changed:
                layout = make_layout(
                    state,
                    selector,
                    args.cwd,
                    scroll_state,
                    live.console.size.height,
                    live.console.size.width,
                    args.list_layout,
                )
                live.update(layout, refresh=True)
            if args.shutdown_file and os.path.exists(args.shutdown_file):
                os.remove(args.shutdown_file)
                break
            time.sleep(input_poll_interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
