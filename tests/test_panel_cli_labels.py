import builtins
import importlib.util
import io
import json
import os
import sys
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import patch

from rich.console import Console


PANEL_PATH = Path(__file__).resolve().parents[1] / "panel" / "copilot-panel.py"
SPEC = importlib.util.spec_from_file_location("session_board_panel", PANEL_PATH)
PANEL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PANEL)


class PanelTodoCleanupTests(unittest.TestCase):
    def test_todo_rows_hide_completed_items_and_count_them(self):
        session = {
            "todos": [
                {"id": "01", "title": "Done thing", "done": True},
                {"id": "02", "title": "Open thing", "done": False},
                {"id": "03", "title": "Also done", "done": True},
            ]
        }
        rows = PANEL.todo_rows(session)
        self.assertEqual([row["summary"] for row in rows], ["[02] … Open thing"])
        self.assertEqual(PANEL.todo_done_count(session), 2)

    def test_todo_done_count_tolerates_plain_string_items(self):
        session = {"todos": ["legacy item", {"title": "x", "done": True}]}
        self.assertEqual(len(PANEL.todo_rows(session)), 1)
        self.assertEqual(PANEL.todo_done_count(session), 1)


class PanelCliLabelTests(unittest.TestCase):
    def test_known_cli_labels_include_distinct_icons(self):
        copilot = PANEL.session_cli_label({"cli": "copilot"}, "shop-demo", False)
        claude = PANEL.session_cli_label({"cli": "claude"}, "notes-app", False)

        self.assertNotIn("Copilot", copilot.plain)
        self.assertTrue(copilot.plain.startswith("  ●"))
        self.assertNotIn("▶", copilot.plain)
        self.assertIn("shop-demo", copilot.plain)
        self.assertNotIn("Claude", claude.plain)
        self.assertTrue(claude.plain.startswith("  ✳"))
        self.assertIn("notes-app", claude.plain)
        self.assertNotEqual(copilot.plain[2], claude.plain[2])
        selected = PANEL.session_cli_label({"cli": "copilot"}, "shop-demo", True)
        self.assertTrue(selected.plain.startswith("▶ ●"))

    def test_active_sessions_panel_uses_english_session_column(self):
        state = {"aliases": {}}
        sessions = [
            ("copilot-id", {"cli": "copilot", "alias": "shop-demo"}),
            ("claude-id", {"cli": "claude", "alias": "notes-app"}),
        ]
        output = io.StringIO()
        console = Console(file=output, width=100, record=True)

        with patch.object(PANEL, "running_sessions", return_value=sessions):
            console.print(PANEL.active_sessions_panel(state, "claude-id"))

        rendered = console.export_text()
        self.assertIn("Sessions", rendered)
        self.assertIn("▶ this panel", rendered)
        self.assertNotIn("CLI / session", rendered)
        self.assertIn("Session", rendered)
        self.assertIn("▶", rendered)
        self.assertNotIn("Copilot", rendered)
        self.assertNotIn("Claude", rendered)
        self.assertIn("●", rendered)
        self.assertIn("✳", rendered)
        self.assertIn("shop-demo", rendered)
        self.assertIn("notes-app", rendered)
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
        self.assertIn("Tab: next list", rendered)
        self.assertIn("↑/↓: select", rendered)
        self.assertIn("Enter: details", rendered)
        self.assertIn("▶ Backlog · 4-6/8", rendered)
        self.assertIn("todo-4", rendered)
        self.assertIn("todo-6", rendered)
        self.assertNotIn("todo-3", rendered)
        self.assertIn("backlog-3", rendered)
        self.assertIn("backlog-5", rendered)
        self.assertNotIn("backlog-2", rendered)

    def test_todo_and_backlog_render_stable_bracketed_ids(self):
        session = {
            "todos": [{"id": "01", "title": "Deploy API", "done": False}],
            "backlog": [{"id": "02", "title": "Add metrics"}],
        }
        output = io.StringIO()
        console = Console(file=output, width=100, record=True)

        console.print(
            PANEL.todo_backlog_panel(
                session,
                {"active": "todo"},
                visible_rows=3,
            )
        )

        rendered = console.export_text()
        self.assertIn("[01]", rendered)
        self.assertIn("Deploy API", rendered)
        self.assertIn("[02]", rendered)
        self.assertIn("Add metrics", rendered)
        self.assertNotIn("{'id': '02'", rendered)

    def test_todo_and_backlog_stack_when_panel_is_narrow(self):
        session = {
            "todos": [{"id": "01", "title": "A readable todo title"}],
            "backlog": [{"id": "02", "title": "A readable backlog title"}],
        }
        narrow_console = Console(file=io.StringIO(), width=80, record=True)
        narrow_console.print(
            PANEL.todo_backlog_panel(
                session,
                {"active": "todo"},
                visible_rows=8,
                screen_width=80,
            )
        )
        narrow_lines = narrow_console.export_text().splitlines()
        todo_header = next(
            index for index, line in enumerate(narrow_lines) if "Todo ·" in line
        )
        backlog_header = next(
            index
            for index, line in enumerate(narrow_lines)
            if "Backlog ·" in line
        )
        self.assertLess(todo_header, backlog_header)
        self.assertIn("A readable todo title", "\n".join(narrow_lines))
        self.assertIn("A readable backlog title", "\n".join(narrow_lines))

        wide_console = Console(file=io.StringIO(), width=120, record=True)
        wide_console.print(
            PANEL.todo_backlog_panel(
                session,
                {"active": "todo"},
                visible_rows=8,
                screen_width=120,
            )
        )
        self.assertTrue(
            any(
                "Todo ·" in line and "Backlog ·" in line
                for line in wide_console.export_text().splitlines()
            )
        )

    def test_todo_and_backlog_layout_can_be_forced(self):
        session = {
            "todos": [{"id": "01", "title": "Deploy API"}],
            "backlog": [{"id": "02", "title": "Add metrics"}],
        }
        stacked_console = Console(file=io.StringIO(), width=120, record=True)
        stacked_console.print(
            PANEL.todo_backlog_panel(
                session,
                visible_rows=8,
                screen_width=120,
                layout_mode="stacked",
            )
        )
        stacked_lines = stacked_console.export_text().splitlines()
        todo_header = next(
            index for index, line in enumerate(stacked_lines) if "Todo ·" in line
        )
        backlog_header = next(
            index
            for index, line in enumerate(stacked_lines)
            if "Backlog ·" in line
        )
        self.assertLess(todo_header, backlog_header)

        columns_console = Console(file=io.StringIO(), width=80, record=True)
        columns_console.print(
            PANEL.todo_backlog_panel(
                session,
                visible_rows=8,
                screen_width=80,
                layout_mode="columns",
            )
        )
        self.assertTrue(
            any(
                "Todo ·" in line and "Backlog ·" in line
                for line in columns_console.export_text().splitlines()
            )
        )

    def test_narrow_panel_stacks_all_four_list_sections(self):
        session = {
            "sessionId": "demo",
            "alias": "demo",
            "cli": "copilot",
            "active": True,
            "currentTask": "Synthetic layout",
            "todos": [{"id": "01", "title": "Todo row"}],
            "backlog": [{"id": "02", "title": "Backlog row"}],
            "messages": [
                {"timestamp": "2027-01-01T10:00:00Z", "text": "Recent message"}
            ],
        }
        state = {
            "activeSessionId": "demo",
            "sessions": {"demo": session},
            "aliases": {"demo": "demo"},
            "inboxes": {
                "demo": [
                    {
                        "fromAlias": "reviewer",
                        "message": "Unread inbox message",
                        "read": False,
                    }
                ]
            },
        }
        console = Console(file=io.StringIO(), record=True, width=80, height=40)

        with patch.object(PANEL, "running_sessions", return_value=[("demo", session)]):
            console.print(
                PANEL.make_layout(
                    state,
                    "demo",
                    scroll_state={"active": "todo"},
                    screen_height=40,
                    screen_width=80,
                )
            )

        lines = console.export_text().splitlines()
        headings = [
            next(index for index, line in enumerate(lines) if label in line)
            for label in ("Todo ·", "Backlog ·", "Recent Messages ·", "Inbox ·")
        ]
        self.assertEqual(headings, sorted(headings))
        rendered = "\n".join(lines)
        for item in ("Todo row", "Backlog row", "Recent message", "Unread inbox message"):
            self.assertIn(item, rendered)

    def test_scroll_keys_switch_and_page_the_focused_list(self):
        scroll_state = {"active": "todo"}
        counts = {"todo": 10, "backlog": 8, "messages": 3, "inbox": 2}
        viewports = {"todo": 3, "backlog": 3, "messages": 2, "inbox": 2}

        PANEL.handle_panel_key(scroll_state, "down", counts, viewports)
        self.assertEqual(scroll_state["todo_selected"], 1)
        self.assertEqual(scroll_state["todo_offset"], 0)
        PANEL.handle_panel_key(scroll_state, "page_down", counts, viewports)
        self.assertEqual(scroll_state["todo_selected"], 6)
        self.assertEqual(scroll_state["todo_offset"], 4)
        PANEL.handle_panel_key(scroll_state, "\t", counts, viewports)
        PANEL.handle_panel_key(scroll_state, "up", counts, viewports)

        self.assertEqual(scroll_state["active"], "backlog")
        self.assertEqual(scroll_state["backlog_offset"], 0)

    def test_windows_down_arrow_moves_todo_selection(self):
        class FakeMsvcrt:
            def __init__(self):
                self.keys = ["\xe0", "P"]

            def kbhit(self):
                return bool(self.keys)

            def getwch(self):
                return self.keys.pop(0)

        scroll_state = {"active": "todo"}
        with (
            patch.object(PANEL, "os", SimpleNamespace(name="nt")),
            patch.dict(sys.modules, {"msvcrt": FakeMsvcrt()}),
        ):
            changed = PANEL.poll_panel_input(
                scroll_state, {"todo": 3}, {"todo": 2}
            )

        self.assertTrue(changed)
        self.assertEqual(scroll_state["todo_selected"], 1)

    def test_windows_input_poll_reports_no_change_when_idle(self):
        class FakeMsvcrt:
            def kbhit(self):
                return False

        with (
            patch.object(PANEL, "os", SimpleNamespace(name="nt")),
            patch.dict(sys.modules, {"msvcrt": FakeMsvcrt()}),
        ):
            changed = PANEL.poll_panel_input({"active": "todo"})

        self.assertFalse(changed)

    def test_tab_cycles_all_lists_and_enter_opens_scrollable_details(self):
        scroll_state = {"active": "todo"}
        counts = {"todo": 2, "backlog": 2, "messages": 2, "inbox": 1}
        viewports = {"todo": 2, "backlog": 2, "messages": 2, "inbox": 1}

        for expected in ("backlog", "messages", "inbox", "todo"):
            PANEL.handle_panel_key(scroll_state, "\t", counts, viewports)
            self.assertEqual(scroll_state["active"], expected)

        PANEL.handle_panel_key(scroll_state, "enter", counts, viewports)
        self.assertTrue(scroll_state["detail_open"])
        PANEL.handle_panel_key(scroll_state, "page_down", counts, viewports)
        self.assertEqual(scroll_state["detail_offset"], 5)
        PANEL.handle_panel_key(scroll_state, "escape", counts, viewports)
        self.assertFalse(scroll_state["detail_open"])
        self.assertEqual(scroll_state["detail_offset"], 0)

    def test_full_details_include_todo_backlog_message_and_inbox_text(self):
        session = {
            "todos": [
                {
                    "title": "Short todo",
                    "description": "Complete todo description",
                    "done": False,
                }
            ],
            "backlog": [
                {
                    "title": "Short backlog",
                    "description": "Complete backlog description",
                }
            ],
            "messages": [
                {"timestamp": "2027-01-01T10:00:00Z", "text": "Full user message body"}
            ],
        }
        state = {
            "inboxes": {
                "backend": [
                    {
                        "read": False,
                        "fromAlias": "frontend",
                        "message": "Full inbox message body",
                    }
                ]
            }
        }

        expected = {
            "todo": "Short todo\n\nComplete todo description",
            "backlog": "Short backlog\n\nComplete backlog description",
            "messages": "Full user message body",
            "inbox": "Full inbox message body",
        }
        for list_name, text in expected.items():
            scroll_state = {"active": list_name, f"{list_name}_selected": 0}
            _, row = PANEL.selected_row(session, state, scroll_state)
            self.assertEqual(row["details"], text)

    def test_details_view_renders_wrapped_full_text(self):
        message = "A complete message with all the words at the end."
        state = {
            "sessions": {
                "session-id": {
                    "messages": [
                        {"timestamp": "2027-01-01T10:00:00Z", "text": message}
                    ]
                }
            },
            "aliases": {},
            "inboxes": {},
        }
        scroll_state = {
            "active": "messages",
            "messages_selected": 0,
            "detail_open": True,
        }
        output = io.StringIO()
        console = Console(file=output, width=40, height=16, record=True)

        with patch.object(PANEL, "running_sessions", return_value=[]):
            layout = PANEL.make_layout(
                state, "session-id", scroll_state=scroll_state
            )

        details = layout["detail-body"].renderable
        self.assertIsInstance(details, PANEL.ScrollableText)
        console.print(details)
        rendered = " ".join(console.export_text().split())
        self.assertIn("A complete message", rendered)
        self.assertIn("words at the end.", rendered)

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
                "claude-shop-demo": "claude-id",
                "shop-demo": "copilot-id",
            },
        }

        with patch.object(PANEL.os, "name", "nt"), patch.object(
            PANEL, "is_pipe_listening", return_value=False
        ):
            running = PANEL.running_sessions(state)

        self.assertEqual([session_id for session_id, _ in running], ["claude-id"])


class PanelStateReadRetryTests(unittest.TestCase):
    def test_load_state_retries_transient_permission_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_file = os.path.join(tmp, "dashboard-state.json")
            with open(state_file, "w", encoding="utf-8") as handle:
                json.dump({"sessions": {"s": {"alias": "x"}}}, handle)

            real_open = builtins.open
            calls = {"count": 0}

            def flaky_open(file, *args, **kwargs):
                if str(file) == state_file:
                    calls["count"] += 1
                    if calls["count"] <= 2:
                        raise PermissionError(13, "denied", str(file))
                return real_open(file, *args, **kwargs)

            with patch.object(PANEL, "STATE_FILE", state_file), patch(
                "builtins.open", flaky_open
            ), patch.object(PANEL.time, "sleep", lambda _seconds: None):
                data = PANEL.load_state()

        self.assertEqual(calls["count"], 3)
        self.assertEqual(data["sessions"]["s"]["alias"], "x")


if __name__ == "__main__":
    unittest.main()
