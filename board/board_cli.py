import argparse
import copy
import ctypes
import hashlib
import json
import os
import platform
import re
import subprocess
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
    data = None
    read_error = None
    for _ in range(10):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            read_error = None
            break
        except FileNotFoundError:
            return new_state()
        except OSError as error:
            # Windows can briefly deny read access while save_state replaces the file.
            read_error = error
            time.sleep(0.15)
    if read_error is not None:
        raise read_error
    return normalize_state(data)


def save_state(state):
    os.makedirs(COPILOT_HOME, exist_ok=True)
    temporary = STATE_FILE + "." + str(os.getpid()) + ".tmp"
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(state, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        for _ in range(10):
            try:
                os.replace(temporary, STATE_FILE)
                return
            except OSError:
                # Readers such as the panel can briefly hold the file; retry the swap.
                time.sleep(0.15)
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


def normalize_directory(path):
    return os.path.normcase(os.path.normpath(str(path or "")))


def find_handoff_source(state, session_id, cwd):
    target = normalize_directory(cwd)
    if not target:
        return None
    best = None
    for other_id, other in state["sessions"].items():
        if other_id == session_id or not isinstance(other, dict):
            continue
        if normalize_directory(other.get("workingDirectory")) != target:
            continue
        has_work = bool(str(other.get("currentTask") or "").strip()) or bool(
            other.get("todos")
        ) or bool(other.get("backlog"))
        if not has_work:
            continue
        if best is None or str(other.get("updatedAt") or "") > str(
            best.get("updatedAt") or ""
        ):
            best = other
    return best


def inherit_previous_work(session, source):
    task = str(source.get("currentTask") or "")
    if task and not task.startswith("Last tool:"):
        session["currentTask"] = task
    session["todos"] = copy.deepcopy(source.get("todos") or [])
    session["backlog"] = copy.deepcopy(source.get("backlog") or [])
    session["itemIdCounter"] = int(source.get("itemIdCounter") or 1)
    session["inheritedFrom"] = source.get("sessionId")
    ensure_item_ids(session)


def ensure_session(state, session_id):
    session = state["sessions"].get(session_id)
    if not isinstance(session, dict):
        session = {}
    session.setdefault("sessionId", session_id)
    session.setdefault("currentTask", "")
    session.setdefault("todos", [])
    session.setdefault("backlog", [])
    session.setdefault("messages", [])
    ensure_item_ids(session)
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


RULES_CONTENT_LIMIT = 16000


def rules_sources():
    """Rule sources watched for mid-session updates.

    The global instructions file is watched by default. Extra sources can be
    declared in ``rules-watch.json`` inside the Copilot home directory::

        {"sources": [{"name": "standarts", "type": "git", "path": "C:\\git\\repo"}]}

    where ``type`` is ``file`` (content hash) or ``git`` (repository HEAD).
    Missing or unreadable sources are skipped, so a broken entry never fails
    a hook event.
    """
    sources = [
        (
            "copilot-instructions",
            "file",
            os.path.join(COPILOT_HOME, "copilot-instructions.md"),
        )
    ]
    try:
        # utf-8-sig: user-edited JSON (e.g. Notepad) may carry a BOM.
        with open(
            os.path.join(COPILOT_HOME, "rules-watch.json"), "r", encoding="utf-8-sig"
        ) as handle:
            config = json.load(handle)
    except (OSError, ValueError):
        return sources
    entries = config.get("sources") if isinstance(config, dict) else None
    if not isinstance(entries, list):
        return sources
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        kind = str(entry.get("type") or entry.get("kind") or "").strip().casefold()
        path = str(entry.get("path") or "").strip()
        if name and kind in ("file", "git") and path:
            sources.append((name, kind, path))
    return sources


def _file_fingerprint(path):
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    return hashlib.sha256(data).hexdigest()[:16]


def _git_head(path):
    if not os.path.isdir(path):
        return None
    try:
        result = subprocess.run(
            ["git", "-C", path, "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    head = result.stdout.strip()
    return head[:16] if head else None


def rules_snapshot():
    """Fingerprint every available rule source; unavailable ones are skipped."""
    snapshot = {}
    for name, kind, path in rules_sources():
        fingerprint = _file_fingerprint(path) if kind == "file" else _git_head(path)
        if fingerprint:
            snapshot[name] = fingerprint
    return snapshot


def _git_log_range(path, old_sha, new_sha):
    if not old_sha:
        return ""
    try:
        result = subprocess.run(
            ["git", "-C", path, "log", "--oneline", "-20", old_sha + ".." + new_sha],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def rules_update_context(seen, current):
    """Describe rule changes between the ``seen`` and ``current`` snapshots."""
    kinds = {name: (kind, path) for name, kind, path in rules_sources()}
    lines = [
        "📜 KURALLAR GÜNCELLENDİ — bu oturum açıldıktan sonra talimat "
        "kaynakları değişti. Aşağıdaki güncel içeriği uygula:"
    ]
    for name in sorted(set(seen) | set(current)):
        old = seen.get(name)
        new = current.get(name)
        if old == new:
            continue
        kind, path = kinds.get(name, ("", ""))
        if new is None:
            lines.append(f"- Kaynak artık okunamıyor veya silindi: {name}")
            continue
        if kind == "file":
            lines.append(f"- Kaynak güncellendi: {name} ({path})")
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as handle:
                    content = handle.read()
            except OSError:
                continue
            content = content.rstrip()
            if len(content) > RULES_CONTENT_LIMIT:
                content = (
                    content[:RULES_CONTENT_LIMIT]
                    + f"\n... [içerik kısaltıldı; tamamı için: {path}]"
                )
            lines.append(content)
        else:
            lines.append(f"- Git kaynağı güncellendi: {name} ({old or '?'} -> {new})")
            log = _git_log_range(path, old, new)
            if log:
                lines.append(log)
    return "\n".join(lines)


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

    event_key = event_name.casefold()
    rules_event = event_key in (
        "sessionstart",
        "session_start",
        "userpromptsubmitted",
        "userpromptsubmit",
        "user_prompt_submit",
    )
    # Snapshot outside the state lock: hashing files or asking git for a HEAD
    # must not hold the dashboard mutex.
    rules_now = rules_snapshot() if rules_event else None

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
        if not session_ended and not session.get("handoffChecked"):
            directory = cwd or session.get("workingDirectory") or ""
            target = normalize_directory(directory)
            if target:
                session["handoffChecked"] = True
                is_empty = not (
                    str(session.get("currentTask") or "").strip()
                    or session.get("todos")
                    or session.get("backlog")
                )
                source = find_handoff_source(state, session_id, directory)
                if is_empty and source:
                    inherit_previous_work(session, source)
                    source["handedOffTo"] = session_id
                for other_id, other in state["sessions"].items():
                    if other_id == session_id or not isinstance(other, dict):
                        continue
                    if normalize_directory(other.get("workingDirectory")) == target:
                        other["active"] = False
        if not session_ended:
            state["activeSessionId"] = session_id

        if session_ended:
            return [], alias, None

        rules_context = None
        if event_key in ("sessionstart", "session_start"):
            # A fresh or resumed session loads instructions at startup, so
            # the current snapshot becomes its baseline; nothing is injected.
            session["rulesSeen"] = rules_now
        elif event_key in (
            "userpromptsubmitted",
            "userpromptsubmit",
            "user_prompt_submit",
        ):
            seen = session.get("rulesSeen")
            if not isinstance(seen, dict) or not seen:
                # First prompt seen by this hook (session predates the
                # feature, or no rule source is readable): baseline silently.
                session["rulesSeen"] = rules_now
            elif rules_now and rules_now != seen:
                rules_context = rules_update_context(seen, rules_now)
                session["rulesSeen"] = rules_now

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
            # Keep an explicitly recorded task; the tool heuristic only
            # fills in while no real task is set.
            current_task = str(session.get("currentTask") or "")
            if not current_task or current_task.startswith("Last tool:"):
                session["currentTask"] = "Last tool: " + str(tool_name)

        unread = consume_messages(state, session_id)
        return unread, alias, rules_context

    (unread, _alias, rules_context), _ = mutate_state(update)
    blocks = []
    if unread:
        lines = ["📬 OKUNMAMIŞ MESAJLAR:"]
        lines.extend(f"- {sender}: {message}" for sender, message in unread)
        blocks.append("\n".join(lines))
    if rules_context:
        blocks.append(rules_context)
    if blocks:
        context = "\n\n".join(blocks)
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
    if isinstance(raw, list):
        return raw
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


def parse_board_lists(
    todos_raw,
    backlog_raw,
    existing_todos,
    existing_backlog,
    next_id=1,
    machine="",
    by="",
):
    existing_rows = []
    for list_name, items in (
        ("todo", existing_todos),
        ("backlog", existing_backlog),
    ):
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                title = str(item.get("title") or item.get("text") or "").strip()
                if not title:
                    continue
                existing_rows.append(
                    {
                        "list": list_name,
                        "id": str(item.get("id") or "").strip(),
                        "title": title,
                        "done": bool(item.get("done", False)),
                        "description": str(item.get("description") or ""),
                        "machine": str(item.get("machine") or "").strip(),
                        "by": str(item.get("by") or "").strip(),
                    }
                )
            elif str(item).strip():
                existing_rows.append(
                    {
                        "list": list_name,
                        "id": "",
                        "title": str(item).strip(),
                        "done": False,
                        "description": "",
                        "machine": "",
                        "by": "",
                    }
                )

    previous_by_id = {}
    previous_by_title = {}
    try:
        next_number = max(1, int(next_id))
    except (TypeError, ValueError):
        next_number = 1
    for row in existing_rows:
        if row["id"]:
            previous_by_id.setdefault(row["id"], row)
            if row["id"].isdigit():
                next_number = max(next_number, int(row["id"]) + 1)
        previous_by_title.setdefault(row["title"], []).append(row)

    used_ids = set()
    used_previous = set()

    def parse_list(raw, list_name, include_done):
        nonlocal next_number
        result = []
        parsed = parse_string_list(raw, "--todos" if include_done else "--backlog")
        for item in parsed:
            if isinstance(item, dict):
                title = str(item.get("title") or item.get("text") or "").strip()
                requested_id = str(item.get("id") or "").strip()
            else:
                title = str(item).strip()
                requested_id = ""
            if not title:
                continue

            previous = previous_by_id.get(requested_id) if requested_id else None
            if previous and (
                previous["id"] in used_ids or id(previous) in used_previous
            ):
                previous = None
            if previous is None:
                candidates = [
                    row
                    for row in previous_by_title.get(title, [])
                    if row["id"] not in used_ids and id(row) not in used_previous
                ]
                previous = next(
                    (row for row in candidates if row["list"] == list_name),
                    candidates[0] if candidates else None,
                )
            if previous:
                used_previous.add(id(previous))

            item_id = requested_id or (previous["id"] if previous else "")
            if not item_id:
                while True:
                    item_id = f"{next_number:02d}"
                    next_number += 1
                    if item_id not in used_ids:
                        break
            if item_id in used_ids:
                raise ValueError(f"Duplicate item ID: {item_id}")
            used_ids.add(item_id)
            if item_id.isdigit():
                next_number = max(next_number, int(item_id) + 1)

            row = {"id": item_id, "title": title}
            if include_done:
                if isinstance(item, dict) and "done" in item:
                    row["done"] = bool(item["done"])
                else:
                    row["done"] = previous["done"] if previous else False
            description = (
                str(item.get("description") or "")
                if isinstance(item, dict)
                else ""
            )
            if not description and previous:
                description = previous["description"]
            if description:
                row["description"] = description
            # Writer provenance: an explicit value wins, then the matched
            # previous row keeps its tag, and only brand-new items are
            # stamped with the caller. Carried-over items never acquire a
            # writer they did not earn.
            item_machine = (
                str(item.get("machine") or "").strip()
                if isinstance(item, dict)
                else ""
            )
            item_by = (
                str(item.get("by") or "").strip()
                if isinstance(item, dict)
                else ""
            )
            if previous:
                row_machine = item_machine or previous["machine"]
                row_by = item_by or previous["by"]
            else:
                row_machine = item_machine or machine
                row_by = item_by or by
            if row_machine:
                row["machine"] = row_machine
            if row_by:
                row["by"] = row_by
            result.append(row)
        return result

    todos = parse_list(todos_raw, "todo", True)
    backlog = parse_list(backlog_raw, "backlog", False)
    return todos, backlog, next_number


def ensure_item_ids(session):
    todos, backlog, next_id = parse_board_lists(
        session.get("todos", []),
        session.get("backlog", []),
        session.get("todos", []),
        session.get("backlog", []),
        session.get("itemIdCounter", 1),
    )
    session["todos"] = todos
    session["backlog"] = backlog
    session["itemIdCounter"] = next_id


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
        writer = (
            alias_for_session(state, session_id)
            or str(session.get("alias") or "")
            or str(session_id)
        )
        (
            session["todos"],
            session["backlog"],
            session["itemIdCounter"],
        ) = parse_board_lists(
            args.todos if args.todos is not None else session.get("todos", []),
            args.backlog if args.backlog is not None else session.get("backlog", []),
            session.get("todos", []),
            session.get("backlog", []),
            session.get("itemIdCounter", 1),
            machine=platform.node(),
            by=str(writer),
        )
        session["updatedAt"] = utc_now()
        return session_id

    session_id, _ = mutate_state(update)
    print(f"Updated board for {session_id}.")


def command_migrate_ids(args):
    def update(state):
        if args.session:
            session_id = resolve_session_id(state, args.session)
            session = state["sessions"].get(session_id)
            if not isinstance(session, dict):
                raise ValueError(f"Unknown session: {args.session}")
            ensure_item_ids(session)
            return 1

        count = 0
        for session in state["sessions"].values():
            if isinstance(session, dict):
                ensure_item_ids(session)
                count += 1
        return count

    count, _ = mutate_state(update)
    print(f"Assigned stable item IDs in {count} session(s).")


HANDOFF_RELPATH = os.path.join("docs", "handoff.md")
HANDOFF_ITEM_RE = re.compile(
    r"^-\s\[( |x|X)\]\s+(?:\[(\d+)\]\s+)?(.+?)"
    r"(?:\s*\(([^()·]+)\s*·\s*([^()·]+)\))?$"
)


def handoff_default_path():
    return os.path.join(os.getcwd(), HANDOFF_RELPATH)


def handoff_provenance(item):
    if not isinstance(item, dict):
        return ""
    machine = str(item.get("machine") or "").strip()
    by = str(item.get("by") or "").strip()
    if machine and by:
        return f" ({machine} · {by})"
    if machine or by:
        return f" ({machine or by})"
    return ""


def render_handoff(session):
    lines = [
        "# Handoff",
        "",
        "Snapshot of the current work for other developers and machines.",
        "Generated by `board_cli.py export-state`; completed items are dropped.",
        "Each open item is tagged with the machine and session that wrote it.",
        "Resume on another machine with `board_cli.py import-state`.",
        "",
        f"- Updated: {session.get('updatedAt') or utc_now()}",
        "",
        "## Current Task",
        "",
        str(session.get("currentTask") or "No task recorded yet."),
        "",
        "## Todo",
        "",
    ]
    for item in session.get("todos") or []:
        if isinstance(item, dict):
            if item.get("done"):
                continue
            item_id = str(item.get("id") or "").strip()
            title = str(item.get("title") or "")
        else:
            item_id, title = "", str(item)
        if title.strip():
            prefix = f"- [ ] [{item_id}] {title}" if item_id else f"- [ ] {title}"
            lines.append(prefix + handoff_provenance(item))
    lines.extend(["", "## Backlog", ""])
    for item in session.get("backlog") or []:
        if isinstance(item, dict):
            item_id = str(item.get("id") or "").strip()
            title = str(item.get("title") or "")
        else:
            item_id, title = "", str(item)
        if title.strip():
            prefix = f"- [ ] [{item_id}] {title}" if item_id else f"- [ ] {title}"
            lines.append(prefix + handoff_provenance(item))
    lines.append("")
    return "\n".join(lines)


def parse_handoff(text):
    task = ""
    todos = []
    backlog = []
    section = None
    for raw in str(text or "").splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            heading = line[3:].strip().casefold()
            if heading.startswith("current task"):
                section = "task"
            elif heading.startswith("todo"):
                section = "todo"
            elif heading.startswith("backlog"):
                section = "backlog"
            else:
                section = None
            continue
        if not line.strip() or line.startswith("#") or line.startswith(">"):
            continue
        if section == "task":
            if not task:
                task = line.strip()
            continue
        if section in ("todo", "backlog"):
            match = HANDOFF_ITEM_RE.match(line)
            if not match:
                continue
            done = match.group(1).lower() == "x"
            item_id = match.group(2) or ""
            title = match.group(3).strip()
            machine = (match.group(4) or "").strip()
            by = (match.group(5) or "").strip()
            if not title:
                continue
            if section == "todo":
                item = {"id": item_id, "title": title, "done": done}
            else:
                item = {"id": item_id, "title": title}
            if machine:
                item["machine"] = machine
            if by:
                item["by"] = by
            if section == "todo":
                todos.append(item)
            else:
                backlog.append(item)
    return task, todos, backlog


def command_export_state(args):
    state = load_state()
    session_id = resolve_session_id(state, args.session)
    if not session_id:
        raise ValueError("No current session; start Copilot or use --session.")
    session = state["sessions"].get(session_id)
    if not isinstance(session, dict):
        session = {}
    out = args.out or handoff_default_path()
    directory = os.path.dirname(out)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(render_handoff(session))
    print(f"Wrote {out}")


def command_import_state(args):
    source = args.file or handoff_default_path()
    try:
        with open(source, "r", encoding="utf-8") as handle:
            text = handle.read()
    except FileNotFoundError:
        raise ValueError(
            f"No handoff file at {source}; run export-state on the source machine "
            "or pass --file."
        ) from None
    task, todos, backlog = parse_handoff(text)

    def update(state):
        session_id = resolve_session_id(state, args.session)
        if not session_id:
            raise ValueError("No current session; start Copilot or use --session.")
        session = ensure_session(state, session_id)
        if task:
            session["currentTask"] = task
        session["todos"], session["backlog"], session["itemIdCounter"] = (
            parse_board_lists(
                json.dumps(todos),
                json.dumps(backlog),
                session.get("todos", []),
                session.get("backlog", []),
                session.get("itemIdCounter", 1),
            )
        )
        session["updatedAt"] = utc_now()
        return session_id

    session_id, _ = mutate_state(update)
    print(
        f"Imported {len(todos)} todo(s) and {len(backlog)} backlog item(s) "
        f"from {source} into {session_id}."
    )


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
    update_parser.add_argument(
        "--todos",
        default=None,
        help='JSON list of todos; omit to keep the current list ("[]" clears it).',
    )
    update_parser.add_argument(
        "--backlog",
        default=None,
        help='JSON list of backlog items; omit to keep the current list ("[]" clears it).',
    )
    update_parser.add_argument("--session")
    update_parser.set_defaults(handler=command_update)

    migrate_parser = commands.add_parser(
        "migrate-ids", help="Assign stable IDs to existing todos and backlog items."
    )
    migrate_parser.add_argument("--session")
    migrate_parser.set_defaults(handler=command_migrate_ids)

    export_parser = commands.add_parser(
        "export-state",
        help="Write the current task, pending todos, and backlog to docs/handoff.md.",
    )
    export_parser.add_argument("--session")
    export_parser.add_argument(
        "--out", help="Output file (default: docs/handoff.md in the current directory)."
    )
    export_parser.set_defaults(handler=command_export_state)

    import_parser = commands.add_parser(
        "import-state",
        help="Load task, todos, and backlog from docs/handoff.md into this session.",
    )
    import_parser.add_argument("--session")
    import_parser.add_argument(
        "--file", help="Handoff file (default: docs/handoff.md in the current directory)."
    )
    import_parser.set_defaults(handler=command_import_state)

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
