import importlib.util
import io
import unittest
from pathlib import Path
from unittest.mock import patch

from rich.console import Console


PANEL_PATH = Path(__file__).resolve().parents[1] / "panel" / "copilot-panel.py"
SPEC = importlib.util.spec_from_file_location("session_board_panel", PANEL_PATH)
PANEL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PANEL)


class PanelCliLabelTests(unittest.TestCase):
    def test_known_cli_labels_include_distinct_icons(self):
        copilot = PANEL.session_cli_label({"cli": "copilot"}, "ArrowFlow", False)
        claude = PANEL.session_cli_label({"cli": "claude"}, "ArrowFlow", False)

        self.assertIn("Copilot", copilot.plain)
        self.assertIn("Claude", claude.plain)
        self.assertNotEqual(copilot.plain[0], claude.plain[0])

    def test_active_sessions_panel_uses_english_cli_column(self):
        state = {"aliases": {}}
        sessions = [
            ("copilot-id", {"cli": "copilot", "alias": "ArrowFlow"}),
            ("claude-id", {"cli": "claude", "alias": "ilac-takip"}),
        ]
        output = io.StringIO()
        console = Console(file=output, width=100, record=True)

        with patch.object(PANEL, "running_sessions", return_value=sessions):
            console.print(PANEL.active_sessions_panel(state, "claude-id"))

        rendered = console.export_text()
        self.assertIn("Sessions", rendered)
        self.assertIn("CLI / session", rendered)
        self.assertIn("Copilot", rendered)
        self.assertIn("Claude", rendered)
        self.assertIn("Updated", rendered)
        self.assertNotIn("Oturumlar", rendered)

    def test_running_claude_session_does_not_require_copilot_pipe(self):
        state = {
            "sessions": {
                "claude-id": {"cli": "claude", "active": True},
                "copilot-id": {"cli": "copilot", "active": True},
            },
            "aliases": {
                "claude-ArrowFlow": "claude-id",
                "ArrowFlow": "copilot-id",
            },
        }

        with patch.object(PANEL.os, "name", "nt"), patch.object(
            PANEL, "is_pipe_listening", return_value=False
        ):
            running = PANEL.running_sessions(state)

        self.assertEqual([session_id for session_id, _ in running], ["claude-id"])


if __name__ == "__main__":
    unittest.main()
