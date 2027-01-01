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

        self.assertNotIn("Copilot", copilot.plain)
        self.assertTrue(copilot.plain.startswith("  ●"))
        self.assertNotIn("▶", copilot.plain)
        self.assertIn("Claude", claude.plain)
        self.assertNotEqual(copilot.plain[2], claude.plain[2])
        selected = PANEL.session_cli_label({"cli": "copilot"}, "ArrowFlow", True)
        self.assertTrue(selected.plain.startswith("▶ ●"))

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
        self.assertIn("▶ this panel", rendered)
        self.assertIn("CLI / session", rendered)
        self.assertIn("▶", rendered)
        self.assertNotIn("Copilot", rendered)
        self.assertIn("●", rendered)
        self.assertIn("Claude", rendered)
        self.assertIn("Updated", rendered)
        self.assertNotIn("Oturumlar", rendered)

    def test_task_and_messages_have_one_line_spacing(self):
        state = {
            "sessions": {"session-id": {"active": True}},
            "aliases": {},
            "inboxes": {},
        }

        with patch.object(PANEL, "running_sessions", return_value=[]):
            layout = PANEL.make_layout(state, "session-id")

        self.assertEqual(
            [child.name for child in layout.children],
            ["sessions", "task", "todos", "messages"],
        )
        self.assertIsInstance(layout["task"].renderable, PANEL.Padding)
        self.assertIsInstance(layout["messages"].renderable, PANEL.Padding)
        self.assertEqual(layout["task"].renderable.top, 1)
        self.assertEqual(layout["messages"].renderable.top, 1)

    def test_todo_and_backlog_lists_scroll_independently(self):
        session = {
            "todos": [{"title": f"todo-{index}", "done": False} for index in range(10)],
            "backlog": [f"backlog-{index}" for index in range(8)],
        }
        scroll_state = {
            "active": "backlog",
            "todo_offset": 4,
            "backlog_offset": 3,
        }
        output = io.StringIO()
        console = Console(file=output, width=100, record=True)

        console.print(PANEL.todo_backlog_panel(session, scroll_state, visible_rows=3))

        rendered = console.export_text()
        self.assertIn("Tab: switch list", rendered)
        self.assertIn("↑/↓: scroll", rendered)
        self.assertIn("▶ Backlog · 4-6/8", rendered)
        self.assertIn("todo-4", rendered)
        self.assertIn("todo-6", rendered)
        self.assertNotIn("todo-3", rendered)
        self.assertIn("backlog-3", rendered)
        self.assertIn("backlog-5", rendered)
        self.assertNotIn("backlog-2", rendered)

    def test_scroll_keys_switch_and_page_the_focused_list(self):
        scroll_state = {"active": "todo", "todo_offset": 0, "backlog_offset": 0}

        PANEL.handle_panel_key(scroll_state, "down")
        self.assertEqual(scroll_state["todo_offset"], 1)
        PANEL.handle_panel_key(scroll_state, "page_down")
        self.assertEqual(scroll_state["todo_offset"], 6)
        PANEL.handle_panel_key(scroll_state, "\t")
        PANEL.handle_panel_key(scroll_state, "up")

        self.assertEqual(scroll_state["active"], "backlog")
        self.assertEqual(scroll_state["backlog_offset"], 0)

    def test_todo_backlog_region_has_more_room_on_taller_terminals(self):
        self.assertGreater(
            PANEL.todo_list_rows(screen_height=40, sessions_height=4),
            PANEL.todo_list_rows(screen_height=24, sessions_height=4),
        )
        self.assertEqual(
            PANEL.todo_list_rows(screen_height=8, sessions_height=4),
            1,
        )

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
