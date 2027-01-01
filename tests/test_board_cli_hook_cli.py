import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


BOARD_PATH = Path(__file__).resolve().parents[1] / "board" / "board_cli.py"
SPEC = importlib.util.spec_from_file_location("session_board_cli", BOARD_PATH)
BOARD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BOARD)


class BoardCliHookTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.previous_home = BOARD.COPILOT_HOME
        self.previous_state_file = BOARD.STATE_FILE
        BOARD.COPILOT_HOME = self.temp_dir.name
        BOARD.STATE_FILE = os.path.join(self.temp_dir.name, "dashboard-state.json")

    def tearDown(self):
        BOARD.COPILOT_HOME = self.previous_home
        BOARD.STATE_FILE = self.previous_state_file
        self.temp_dir.cleanup()

    def run_hook(self, payload, cli):
        stdin = io.StringIO(json.dumps(payload))
        with patch("sys.stdin", stdin), patch.dict(os.environ, {"SESSION_BOARD_ALIAS": ""}):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                BOARD.handle_hook(cli)
        return output.getvalue()

    def test_claude_session_start_records_cli_and_namespaced_alias(self):
        self.run_hook(
            {
                "session_id": "claude-session",
                "hook_event_name": "SessionStart",
                "cwd": os.path.join("workspaces", "ArrowFlow"),
            },
            "claude",
        )

        session = BOARD.load_state()["sessions"]["claude-session"]
        self.assertEqual(session["cli"], "claude")
        self.assertEqual(session["alias"], "claude-ArrowFlow")
        self.assertTrue(session["active"])

    def test_claude_session_end_marks_session_inactive(self):
        cwd = os.path.join("workspaces", "ArrowFlow")
        self.run_hook(
            {
                "session_id": "claude-session",
                "hook_event_name": "SessionStart",
                "cwd": cwd,
            },
            "claude",
        )
        self.run_hook(
            {
                "session_id": "claude-session",
                "hook_event_name": "SessionEnd",
                "cwd": cwd,
            },
            "claude",
        )

        session = BOARD.load_state()["sessions"]["claude-session"]
        self.assertEqual(session["cli"], "claude")
        self.assertFalse(session["active"])

    def test_claude_hook_returns_claude_context_shape(self):
        state = BOARD.load_state()
        state["inboxes"]["claude-ArrowFlow"] = [
            {
                "read": False,
                "fromAlias": "session-board",
                "message": "Panel refreshed.",
            }
        ]
        BOARD.save_state(state)

        output = self.run_hook(
            {
                "session_id": "claude-session",
                "hook_event_name": "UserPromptSubmit",
                "cwd": os.path.join("workspaces", "ArrowFlow"),
                "prompt": "Check the dashboard.",
            },
            "claude",
        )

        payload = json.loads(output)
        hook_output = payload["hookSpecificOutput"]
        self.assertEqual(hook_output["hookEventName"], "UserPromptSubmit")
        self.assertIn("Panel refreshed.", hook_output["additionalContext"])


if __name__ == "__main__":
    unittest.main()
