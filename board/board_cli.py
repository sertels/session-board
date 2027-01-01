import argparse
import ctypes
import json
import os
import sys
import time


COPILOT_HOME = os.environ.get(
    "COPILOT_HOME", os.path.join(os.path.expanduser("~"), ".copilot")
)
STATE_FILE = os.path.join(COPILOT_HOME, "dashboard-state.json")
MUTEX_NAME = "Local\\CopilotSessionBoardState"
LOCK_TIMEOUT_MS = 15000

if os.name == "nt":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _create_mutex = _kernel32.CreateMutexW
    _create_mutex.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    _create_mutex.restype = ctypes.c_void_p
    _wait_for_single_object = _kernel32.WaitForSingleObject
    _wait_for_single_object.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    _wait_for_single_object.restype = ctypes.c_uint32
    _release_mutex = _kernel32.ReleaseMutex
    _release_mutex.argtypes = (ctypes.c_void_p,)
    _release_mutex.restype = ctypes.c_bool
    _close_handle = _kernel32.CloseHandle
    _close_handle.argtypes = (ctypes.c_void_p,)
    _close_handle.restype = ctypes.c_bool


def new_state():
    return {
        "activeSessionId": None,
        "sessions": {},
        "aliases": {},
        "inboxes": {},
        "hopCount": 0,
    }


def normalize_state(state):
    base = new_state()
    if not isinstance(state, dict):
        return base
    for key in base:
        if key in state:
            base[key] = state[key]
    if not isinstance(base["sessions"], dict):
        base["sessions"] = {}
    if not isinstance(base["aliases"], dict):
        base["aliases"] = {}
    if not isinstance(base["inboxes"], dict):
        base["inboxes"] = {}
    try:
        base["hopCount"] = max(0, int(base["hopCount"]))
    except (TypeError, ValueError):
        base["hopCount"] = 0
    return base


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as handle:
            return normalize_state(json.load(handle))
    except FileNotFoundError:
        return new_state()


def save_state(state):
    os.makedirs(COPILOT_HOME, exist_ok=True)
    temporary = STATE_FILE + "." + str(os.getpid()) + ".tmp"
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(state, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, STATE_FILE)
    except Exception:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def acquire_lock():
    if os.name != "nt":
        return None
    handle = _create_mutex(None, False, MUTEX_NAME)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    result = _wait_for_single_object(handle, LOCK_TIMEOUT_MS)
    if result not in (0, 0x80):
        _close_handle(handle)
        if result == 0x102:
            raise TimeoutError("Timed out waiting for the dashboard state lock.")
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def release_lock(handle):
    if handle:
        _release_mutex(handle)
        _close_handle(handle)


def mutate_state(mutator):
    lock = acquire_lock()
    try:
        state = load_state()
        result = mutator(state)
        save_state(state)
        return result, state
    finally:
        release_lock(lock)


def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def safe_alias(value):
    chars = []
    for char in str(value or ""):
        if char.isascii() and (char.isalnum() or char in "._-"):
            chars.append(char)
        else:
            chars.append("-")
    result = "".join(chars).strip(".-_")[:80]
    return result or "session"


def alias_for_session(state, session_id):
    for name, assigned_id in state["aliases"].items():
        if str(assigned_id).casefold() == str(session_id).casefold():
            return name
    session = state["sessions"].get(session_id, {})
    if isinstance(session, dict):
        return session.get("alias")
    return None


def resolve_session_id(state, selector):
    if selector:
        wanted = str(selector).casefold()
        for name, session_id in state["aliases"].items():
            if str(name).casefold() == wanted:
                return str(session_id)
        for session_id in state["sessions"]:
            if str(session_id).casefold() == wanted:
                return str(session_id)
        return str(selector)
    env_alias = os.environ.get("SESSION_BOARD_ALIAS")
    if env_alias:
        wanted = safe_alias(env_alias).casefold()
        for name, session_id in state["aliases"].items():
            if str(name).casefold() == wanted:
                return str(session_id)
    session_id = state.get("activeSessionId")
    return str(session_id) if session_id else None


def ensure_session(state, session_id):
    session = state["sessions"].get(session_id)
    if not isinstance(session, dict):
        session = {}
    session.setdefault("sessionId", session_id)
    session.setdefault("currentTask", "")
    session.setdefault("todos", [])
    session.setdefault("backlog", [])
    session.setdefault("messages", [])
    state["sessions"][session_id] = session
    return session


def pending_messages(state, targets):
    result = []
    seen = set()
    for target in targets:
        messages = state["inboxes"].get(target, [])
        if not isinstance(messages, list):
            continue
        for message in messages:
            if not isinstance(message, dict) or message.get("read") is not False:
                continue
            marker = (target, id(message))
            if marker in seen:
                continue
            seen.add(marker)
            result.append((target, message))
    return result


def consume_messages(state, session_id):
    targets = [session_id]
    targets.extend(
        name
        for name, assigned_id in state["aliases"].items()
        if str(assigned_id).casefold() == session_id.casefold()
    )
    consumed = []
    for target in targets:
        messages = state["inboxes"].get(target, [])
        if not isinstance(messages, list):
            continue
        for message in messages:
            if isinstance(message, dict) and message.get("read") is False:
                message["read"] = True
                consumed.append(
                    (
                        str(message.get("fromAlias") or message.get("fromSessionId") or "?"),
                        str(message.get("message") or ""),
                    )
                )
    return consumed


def event_session_id(payload):
    return str(payload.get("sessionId") or payload.get("session_id") or "").strip()


def handle_hook(cli):
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError as error:
        raise ValueError(f"Hook input was not valid JSON: {error}") from error
    if not isinstance(payload, dict):
        raise ValueError("Hook input must be a JSON object.")

    session_id = event_session_id(payload)
    if not session_id:
        print("{}")
        return

    prompt = payload.get("prompt")
    tool_name = payload.get("toolName") or payload.get("tool_name")
    cwd = str(payload.get("cwd") or "")
    event_name = str(payload.get("hook_event_name") or "")
    session_ended = event_name.casefold() == "sessionend"
    now = utc_now()

    def update(state):
        session = ensure_session(state, session_id)
        session["cli"] = cli
        session["updatedAt"] = now
        session["active"] = not session_ended
        if cwd:
            session["workingDirectory"] = cwd
        alias = os.environ.get("SESSION_BOARD_ALIAS")
        if not alias and cwd:
            alias = os.path.basename(os.path.normpath(cwd))
            if cli == "claude":
                alias = "claude-" + alias
        if alias:
            alias = safe_alias(alias)
            session["alias"] = alias
            state["aliases"][alias] = session_id
        if not session_ended:
            state["activeSessionId"] = session_id

        if session_ended:
            return [], alias

        if isinstance(prompt, str):
            synthetic_wake = prompt.strip().casefold().startswith(
                "gelen kutunda yeni mesaj var, kontrol et"
            )
            if not synthetic_wake:
                state["hopCount"] = 0
            messages = session.get("messages", [])
            if not isinstance(messages, list):
                messages = []
            messages.append({"text": prompt, "timestamp": now})
            session["messages"] = messages[-10:]
        elif tool_name:
            session["currentTask"] = "Last tool: " + str(tool_name)

        unread = consume_messages(state, session_id)
        return unread, alias

    (unread, _alias), _ = mutate_state(update)
    if unread:
        lines = ["📬 OKUNMAMIŞ MESAJLAR:"]
        lines.extend(f"- {sender}: {message}" for sender, message in unread)
        context = "\n".join(lines)
        if cli == "claude":
            result = {
                "hookSpecificOutput": {
                    "hookEventName": event_name,
                    "additionalContext": context,
                }
            }
        else:
            result = {"additionalContext": context}
    else:
        result = {}
    print(json.dumps(result, ensure_ascii=False))


def parse_string_list(raw, label):
    value = str(raw or "").strip()
    if not value:
        return []
    if value.startswith("["):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as error:
            raise ValueError(f"{label} must be a valid JSON list: {error}") from error
        if not isinstance(parsed, list):
            raise ValueError(f"{label} JSON value must be a list.")
        return parsed
    return [item.strip() for item in value.split(",") if item.strip()]


def parse_todos(raw, existing):
    parsed = parse_string_list(raw, "--todos")
    if not isinstance(existing, list):
        existing = []
    previous = {
        str(item.get("title")): bool(item.get("done"))
        for item in existing
        if isinstance(item, dict) and item.get("title")
    }
    todos = []
    for item in parsed:
        if isinstance(item, dict):
            title = str(item.get("title") or "").strip()
            if title:
                todos.append({"title": title, "done": bool(item.get("done", False))})
        elif str(item).strip():
            title = str(item).strip()
            todos.append({"title": title, "done": previous.get(title, False)})
    return todos


def wake_target(target):
    try:
        import pywintypes
        import win32con
        import win32file
    except ImportError as error:
        return False, f"pywin32 is unavailable: {error}"

    pipe_path = r"\\.\pipe\copilot-" + target
    try:
        handle = win32file.CreateFile(
            pipe_path,
            win32con.GENERIC_WRITE,
            0,
            None,
            win32con.OPEN_EXISTING,
            win32con.FILE_ATTRIBUTE_NORMAL,
            None,
        )
        try:
            win32file.WriteFile(handle, b"wake")
        finally:
            win32file.CloseHandle(handle)
        return True, None
    except pywintypes.error as error:
        return False, str(error)


def command_alias(args):
    name = safe_alias(args.name)

    def update(state):
        session_id = resolve_session_id(state, args.session)
        if not session_id:
            raise ValueError("No current session ID; provide --session or start Copilot first.")
        session = ensure_session(state, session_id)
        previous = session.get("alias")
        if previous and previous != name and state["aliases"].get(previous) == session_id:
            del state["aliases"][previous]
        session["alias"] = name
        session["updatedAt"] = utc_now()
        session["active"] = True
        state["aliases"][name] = session_id
        state["activeSessionId"] = session_id
        return session_id, pending_messages(state, [name, session_id])

    (session_id, unread), _ = mutate_state(update)
    print(f"{name} -> {session_id}")
    if unread:
        print("Bekleyen mesajlar:")
        for _target, message in unread:
            sender = message.get("fromAlias") or message.get("fromSessionId") or "?"
            print(f"- {sender}: {message.get('message', '')}")
    else:
        print("Bekleyen mesaj yok.")


def command_send(args):
    target_arg = str(args.target).strip()
    message_text = str(args.msg).strip()
    if not target_arg or not message_text:
        raise ValueError("--target ve --msg boş olamaz.")

    def update(state):
        target = next(
            (
                str(name)
                for name in state["aliases"]
                if str(name).casefold() == target_arg.casefold()
            ),
            target_arg,
        )
        sender = args.sender or os.environ.get("SESSION_BOARD_ALIAS")
        if not sender:
            sender = alias_for_session(state, state.get("activeSessionId")) or "unknown"
        queue = state["inboxes"].get(target, [])
        if not isinstance(queue, list):
            queue = []
        queue.append(
            {
                "fromAlias": safe_alias(sender),
                "fromSessionId": state.get("activeSessionId"),
                "message": message_text,
                "createdAt": utc_now(),
                "read": False,
            }
        )
        state["inboxes"][target] = queue
        should_wake = state["hopCount"] < 5
        if should_wake:
            state["hopCount"] += 1
        pipe_target = target
        if target in state["aliases"]:
            pipe_target = safe_alias(target)
        else:
            pipe_target = next(
                (
                    safe_alias(alias)
                    for alias, session_id in state["aliases"].items()
                    if str(session_id).casefold() == target.casefold()
                ),
                safe_alias(target),
            )
        return target, pipe_target, should_wake

    (target, pipe_target, should_wake), _ = mutate_state(update)
    print(f"Queued message for {target}.")
    if should_wake:
        woke, error = wake_target(pipe_target)
        if woke:
            print(f"Wake signal written to {pipe_target}; PTY delivery is not confirmed.")
        else:
            print(f"Target is not currently reachable; message remains queued. ({error})")
    else:
        print("Wake limit reached (hopCount >= 5); message remains queued.")


def command_update(args):
    def update(state):
        session_id = resolve_session_id(state, args.session)
        if not session_id:
            raise ValueError("No current session; start Copilot or use --session.")
        session = ensure_session(state, session_id)
        session["currentTask"] = args.task
        session["todos"] = parse_todos(args.todos, session.get("todos", []))
        session["backlog"] = [
            str(item).strip()
            for item in parse_string_list(args.backlog, "--backlog")
            if str(item).strip()
        ]
        session["updatedAt"] = utc_now()
        return session_id

    session_id, _ = mutate_state(update)
    print(f"Updated board for {session_id}.")


def build_parser():
    parser = argparse.ArgumentParser(description="Local multi-CLI session board and inbox.")
    commands = parser.add_subparsers(dest="command", required=True)

    alias_parser = commands.add_parser("alias", help="Assign an alias to a session.")
    alias_parser.add_argument("--name", required=True)
    alias_parser.add_argument("--session")
    alias_parser.set_defaults(handler=command_alias)

    send_parser = commands.add_parser("send", help="Queue a message for another session.")
    send_parser.add_argument("--target", required=True)
    send_parser.add_argument("--msg", required=True)
    send_parser.add_argument("--from", dest="sender")
    send_parser.set_defaults(handler=command_send)

    update_parser = commands.add_parser("update", help="Update the current task, todos, and backlog.")
    update_parser.add_argument("--task", required=True)
    update_parser.add_argument("--todos", default="[]")
    update_parser.add_argument("--backlog", default="[]")
    update_parser.add_argument("--session")
    update_parser.set_defaults(handler=command_update)

    hook_parser = commands.add_parser("hook", help="Handle a CLI hook JSON event.")
    hook_parser.add_argument("--cli", choices=("copilot", "claude"), default="copilot")
    hook_parser.set_defaults(handler=lambda args: handle_hook(args.cli))
    return parser


def main():
    args = build_parser().parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        args.handler(args)
    except (OSError, ValueError, TimeoutError, json.JSONDecodeError) as error:
        print(f"board_cli: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
