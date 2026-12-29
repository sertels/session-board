import json
import os
import sys


COPILOT_HOME = os.environ.get(
    "COPILOT_HOME", os.path.join(os.path.expanduser("~"), ".copilot")
)
STATE_FILE = os.path.join(COPILOT_HOME, "dashboard-state.json")
SESSION_STATE_DIR = os.path.join(COPILOT_HOME, "session-state")


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def workspace_name(session_id):
    if not session_id:
        return None
    workspace_file = os.path.join(SESSION_STATE_DIR, session_id, "workspace.yaml")
    try:
        with open(workspace_file, "r", encoding="utf-8") as handle:
            for line in handle:
                key, separator, value = line.partition(":")
                if separator and key.strip() == "name":
                    return value.strip().strip('"').strip("'") or None
    except OSError:
        return None
    return None


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        status = json.load(sys.stdin)
    except (OSError, json.JSONDecodeError):
        status = {}
    if not isinstance(status, dict):
        status = {}

    session_id = str(status.get("session_id") or "").strip()
    dashboard = read_json(STATE_FILE)
    sessions = dashboard.get("sessions", {})
    aliases = dashboard.get("aliases", {})
    session = sessions.get(session_id, {}) if isinstance(sessions, dict) else {}
    if not isinstance(session, dict):
        session = {}

    alias = session.get("alias")
    if not alias and isinstance(aliases, dict):
        alias = next(
            (
                str(name)
                for name, assigned_id in aliases.items()
                if str(assigned_id).casefold() == session_id.casefold()
            ),
            None,
        )

    cwd = str(status.get("cwd") or "")
    name = (
        alias
        or session.get("sessionName")
        or status.get("session_name")
        or workspace_name(session_id)
        or os.path.basename(os.path.normpath(cwd))
        or "Copilot"
    )
    short_id = session_id[:6] if session_id else "------"
    print(f"{str(name).strip() or 'Copilot'} | {short_id}")


if __name__ == "__main__":
    main()
