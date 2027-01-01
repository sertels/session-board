import argparse
import contextlib
import importlib.util
import io
import json
import os
import subprocess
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

    def test_item_ids_are_unique_stable_and_shared_across_todo_and_backlog(self):
        todos, backlog, next_id = BOARD.parse_board_lists(
            json.dumps(
                [
                    {"title": "Keep task", "done": True},
                    {"title": "Promote task", "done": False},
                ]
            ),
            json.dumps(["New backlog"]),
            [{"id": "01", "title": "Keep task", "done": True}],
            [{"id": "02", "title": "Promote task"}],
            next_id=3,
        )

        self.assertEqual([item["id"] for item in todos], ["01", "02"])
        self.assertEqual([item["id"] for item in backlog], ["03"])
        self.assertEqual(next_id, 4)

        moved_todos, moved_backlog, next_id = BOARD.parse_board_lists(
            json.dumps([{"id": "02", "title": "Promote task", "done": False}]),
            json.dumps(["Keep task", "New backlog", "Another backlog"]),
            todos,
            backlog,
            next_id=next_id,
        )

        self.assertEqual([item["id"] for item in moved_todos], ["02"])
        self.assertEqual([item["id"] for item in moved_backlog], ["01", "03", "04"])
        self.assertEqual(next_id, 5)

    def test_ensure_session_migrates_legacy_lists_without_reusing_ids(self):
        state = {
            "sessions": {
                "session-id": {
                    "todos": ["First todo"],
                    "backlog": ["First backlog"],
                    "itemIdCounter": 1,
                }
            }
        }

        session = BOARD.ensure_session(state, "session-id")

        self.assertEqual(session["todos"][0]["id"], "01")
        self.assertEqual(session["backlog"][0]["id"], "02")
        self.assertEqual(session["itemIdCounter"], 3)

        session["todos"] = []
        next_todos, next_backlog, next_id = BOARD.parse_board_lists(
            "[]",
            json.dumps(["New todo"]),
            session["todos"],
            session["backlog"],
            session["itemIdCounter"],
        )
        self.assertEqual(next_backlog[0]["id"], "03")
        self.assertEqual(next_id, 4)
        self.assertEqual(next_todos, [])

    def test_claude_session_start_records_cli_and_namespaced_alias(self):
        self.run_hook(
            {
                "session_id": "claude-session",
                "hook_event_name": "SessionStart",
                "cwd": os.path.join("workspaces", "shop-demo"),
            },
            "claude",
        )

        session = BOARD.load_state()["sessions"]["claude-session"]
        self.assertEqual(session["cli"], "claude")
        self.assertEqual(session["alias"], "claude-shop-demo")
        self.assertTrue(session["active"])

    def test_new_session_inherits_previous_work_and_closes_old_sessions(self):
        cwd = os.path.join("workspaces", "SessionBoard")
        self.run_hook(
            {
                "session_id": "old-session",
                "hook_event_name": "SessionStart",
                "cwd": cwd,
            },
            "copilot",
        )
        state = BOARD.load_state()
        old = state["sessions"]["old-session"]
        old["currentTask"] = "Refactor the panel"
        old["todos"] = [{"id": "01", "title": "Old todo", "done": False}]
        old["backlog"] = [{"id": "02", "title": "Old backlog"}]
        old["itemIdCounter"] = 3
        BOARD.save_state(state)

        self.run_hook(
            {
                "session_id": "new-session",
                "hook_event_name": "SessionStart",
                "cwd": cwd,
            },
            "copilot",
        )

        state = BOARD.load_state()
        new = state["sessions"]["new-session"]
        self.assertEqual(new["currentTask"], "Refactor the panel")
        self.assertEqual([item["title"] for item in new["todos"]], ["Old todo"])
        self.assertEqual([item["title"] for item in new["backlog"]], ["Old backlog"])
        self.assertEqual(new["itemIdCounter"], 3)
        self.assertEqual(new["inheritedFrom"], "old-session")
        self.assertEqual(state["sessions"]["old-session"]["handedOffTo"], "new-session")
        self.assertFalse(state["sessions"]["old-session"]["active"])

    def test_handoff_runs_once_and_skips_sessions_in_other_folders(self):
        cwd = os.path.join("workspaces", "SessionBoard")
        self.run_hook(
            {
                "session_id": "old-session",
                "hook_event_name": "SessionStart",
                "cwd": cwd,
            },
            "copilot",
        )
        state = BOARD.load_state()
        old = state["sessions"]["old-session"]
        old["backlog"] = [{"id": "01", "title": "Old backlog"}]
        old["itemIdCounter"] = 2
        BOARD.save_state(state)

        self.run_hook(
            {
                "session_id": "other-folder-session",
                "hook_event_name": "SessionStart",
                "cwd": os.path.join("workspaces", "OtherProject"),
            },
            "copilot",
        )
        other = BOARD.load_state()["sessions"]["other-folder-session"]
        self.assertNotIn("inheritedFrom", other)

        self.run_hook(
            {
                "session_id": "new-session",
                "hook_event_name": "SessionStart",
                "cwd": cwd,
            },
            "copilot",
        )
        state = BOARD.load_state()
        new = state["sessions"]["new-session"]
        self.assertEqual([item["title"] for item in new["backlog"]], ["Old backlog"])
        self.assertEqual(new["inheritedFrom"], "old-session")

        state = BOARD.load_state()
        state["sessions"]["old-session"]["backlog"].append(
            {"id": "02", "title": "Late backlog"}
        )
        BOARD.save_state(state)
        self.run_hook(
            {
                "session_id": "new-session",
                "hook_event_name": "UserPromptSubmit",
                "cwd": cwd,
                "prompt": "Continue the work.",
            },
            "copilot",
        )
        new = BOARD.load_state()["sessions"]["new-session"]
        self.assertEqual([item["title"] for item in new["backlog"]], ["Old backlog"])

    def test_update_task_without_list_flags_preserves_todos_and_backlog(self):
        state = BOARD.load_state()
        state["activeSessionId"] = "session-id"
        session = BOARD.ensure_session(state, "session-id")
        session["todos"] = [{"id": "01", "title": "Old todo", "done": True}]
        session["backlog"] = [{"id": "02", "title": "Old backlog"}]
        session["itemIdCounter"] = 3
        BOARD.save_state(state)

        args = BOARD.build_parser().parse_args(["update", "--task", "New task"])
        with contextlib.redirect_stdout(io.StringIO()):
            BOARD.command_update(args)

        session = BOARD.load_state()["sessions"]["session-id"]
        self.assertEqual(session["currentTask"], "New task")
        self.assertEqual(
            session["todos"], [{"id": "01", "title": "Old todo", "done": True}]
        )
        self.assertEqual(session["backlog"], [{"id": "02", "title": "Old backlog"}])
        self.assertEqual(session["itemIdCounter"], 3)

        args = BOARD.build_parser().parse_args(
            ["update", "--task", "Another task", "--todos", "[]"]
        )
        with contextlib.redirect_stdout(io.StringIO()):
            BOARD.command_update(args)

        session = BOARD.load_state()["sessions"]["session-id"]
        self.assertEqual(session["todos"], [])
        self.assertEqual(session["backlog"], [{"id": "02", "title": "Old backlog"}])

    def test_export_state_writes_pending_work_and_import_restores_it(self):
        state = BOARD.load_state()
        state["activeSessionId"] = "source-session"
        session = BOARD.ensure_session(state, "source-session")
        session["currentTask"] = "Ship the handoff file"
        session["todos"] = [
            {"id": "01", "title": "Done thing", "done": True},
            {"id": "02", "title": "Pending thing", "done": False},
        ]
        session["backlog"] = [{"id": "03", "title": "Later thing"}]
        session["itemIdCounter"] = 4
        BOARD.save_state(state)

        out_path = os.path.join(self.temp_dir.name, "docs", "handoff.md")
        args = BOARD.build_parser().parse_args(
            ["export-state", "--out", out_path]
        )
        with contextlib.redirect_stdout(io.StringIO()):
            BOARD.command_export_state(args)

        with open(out_path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("Ship the handoff file", text)
        self.assertIn("Pending thing", text)
        self.assertIn("Later thing", text)
        self.assertNotIn("Done thing", text)
        self.assertIn("Updated:", text)
        self.assertNotIn("Machine:", text)
        self.assertNotIn("- Session:", text)

        fresh = BOARD.new_state()
        fresh["activeSessionId"] = "fresh-session"
        fresh["sessions"]["fresh-session"] = {"sessionId": "fresh-session"}
        BOARD.save_state(fresh)

        args = BOARD.build_parser().parse_args(
            ["import-state", "--file", out_path]
        )
        with contextlib.redirect_stdout(io.StringIO()):
            BOARD.command_import_state(args)

        imported = BOARD.load_state()["sessions"]["fresh-session"]
        self.assertEqual(imported["currentTask"], "Ship the handoff file")
        self.assertEqual(
            imported["todos"], [{"id": "02", "title": "Pending thing", "done": False}]
        )
        self.assertEqual(imported["backlog"], [{"id": "03", "title": "Later thing"}])

    def test_tool_hook_keeps_explicit_task_and_fills_placeholder(self):
        state = BOARD.load_state()
        state["activeSessionId"] = "tool-task-session"
        session = BOARD.ensure_session(state, "tool-task-session")
        session["currentTask"] = "Ship the panel fix"
        BOARD.save_state(state)

        self.run_hook(
            {
                "session_id": "tool-task-session",
                "hook_event_name": "PostToolUse",
                "toolName": "edit",
            },
            "copilot",
        )
        kept = BOARD.load_state()["sessions"]["tool-task-session"]["currentTask"]
        self.assertEqual(kept, "Ship the panel fix")

        state = BOARD.load_state()
        state["sessions"]["tool-task-session"]["currentTask"] = "Last tool: read"
        BOARD.save_state(state)
        self.run_hook(
            {
                "session_id": "tool-task-session",
                "hook_event_name": "PostToolUse",
                "toolName": "powershell",
            },
            "copilot",
        )
        filled = BOARD.load_state()["sessions"]["tool-task-session"]["currentTask"]
        self.assertEqual(filled, "Last tool: powershell")

    def test_handoff_tags_each_open_item_with_its_writer(self):
        state = BOARD.load_state()
        state["activeSessionId"] = "writer-one"
        session = BOARD.ensure_session(state, "writer-one")
        session["alias"] = "writer-one"
        BOARD.save_state(state)

        args = BOARD.build_parser().parse_args(
            [
                "update",
                "--task",
                "Tagged handoff items",
                "--todos",
                '[{"id": "01", "title": "Written by writer-one", "done": false}]',
                "--backlog",
                '[{"id": "02", "title": "Later by writer-one"}]',
            ]
        )
        with contextlib.redirect_stdout(io.StringIO()):
            BOARD.command_update(args)

        written = BOARD.load_state()["sessions"]["writer-one"]
        self.assertEqual(written["todos"][0]["by"], "writer-one")
        self.assertEqual(written["todos"][0]["machine"], BOARD.platform.node())
        self.assertEqual(written["backlog"][0]["by"], "writer-one")

        out_path = os.path.join(self.temp_dir.name, "docs", "tagged-handoff.md")
        args = BOARD.build_parser().parse_args(["export-state", "--out", out_path])
        with contextlib.redirect_stdout(io.StringIO()):
            BOARD.command_export_state(args)
        with open(out_path, "r", encoding="utf-8") as handle:
            text = handle.read()
        machine = BOARD.platform.node()
        self.assertIn(
            f"- [ ] [01] Written by writer-one ({machine} · writer-one)", text
        )
        self.assertIn(
            f"- [ ] [02] Later by writer-one ({machine} · writer-one)", text
        )

        fresh = BOARD.new_state()
        fresh["activeSessionId"] = "reader-session"
        fresh["sessions"]["reader-session"] = {"sessionId": "reader-session"}
        BOARD.save_state(fresh)

        args = BOARD.build_parser().parse_args(["import-state", "--file", out_path])
        with contextlib.redirect_stdout(io.StringIO()):
            BOARD.command_import_state(args)

        imported = BOARD.load_state()["sessions"]["reader-session"]
        self.assertEqual(imported["todos"][0]["title"], "Written by writer-one")
        self.assertEqual(imported["todos"][0]["by"], "writer-one")
        self.assertEqual(imported["todos"][0]["machine"], machine)
        self.assertEqual(imported["backlog"][0]["by"], "writer-one")

        # A second developer re-submits an imported item unchanged: the
        # original writer tag must survive the carry-over.
        args = BOARD.build_parser().parse_args(
            [
                "update",
                "--task",
                "Tagged handoff items",
                "--todos",
                '[{"id": "01", "title": "Written by writer-one", "done": false}]',
            ]
        )
        with contextlib.redirect_stdout(io.StringIO()):
            BOARD.command_update(args)

        carried = BOARD.load_state()["sessions"]["reader-session"]["todos"][0]
        self.assertEqual(carried["by"], "writer-one")
        self.assertEqual(carried["machine"], machine)

    def test_claude_session_end_marks_session_inactive(self):
        cwd = os.path.join("workspaces", "shop-demo")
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
        state["inboxes"]["claude-shop-demo"] = [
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
                "cwd": os.path.join("workspaces", "shop-demo"),
                "prompt": "Check the dashboard.",
            },
            "claude",
        )

        payload = json.loads(output)
        hook_output = payload["hookSpecificOutput"]
        self.assertEqual(hook_output["hookEventName"], "UserPromptSubmit")
        self.assertIn("Panel refreshed.", hook_output["additionalContext"])

    def test_rules_baseline_is_recorded_at_session_start(self):
        instructions = os.path.join(self.temp_dir.name, "copilot-instructions.md")
        with open(instructions, "w", encoding="utf-8") as handle:
            handle.write("# Rules version 1\n")

        self.run_hook(
            {
                "session_id": "rules-session",
                "hook_event_name": "SessionStart",
                "cwd": os.path.join("workspaces", "rules-demo"),
            },
            "copilot",
        )

        session = BOARD.load_state()["sessions"]["rules-session"]
        self.assertIn("copilot-instructions", session["rulesSeen"])

    def test_rule_change_is_injected_once_on_the_next_prompt(self):
        instructions = os.path.join(self.temp_dir.name, "copilot-instructions.md")
        with open(instructions, "w", encoding="utf-8") as handle:
            handle.write("# Rules version 1\n")
        cwd = os.path.join("workspaces", "rules-demo")
        self.run_hook(
            {
                "session_id": "rules-session",
                "hook_event_name": "SessionStart",
                "cwd": cwd,
            },
            "copilot",
        )

        with open(instructions, "w", encoding="utf-8") as handle:
            handle.write("# Rules version 2\nAlways cite your sources.\n")

        output = self.run_hook(
            {
                "session_id": "rules-session",
                "hook_event_name": "UserPromptSubmit",
                "cwd": cwd,
                "prompt": "Continue the work.",
            },
            "copilot",
        )
        payload = json.loads(output)
        context = payload["additionalContext"]
        self.assertIn("KURALLAR GÜNCELLENDİ", context)
        self.assertIn("Always cite your sources.", context)

        # An unchanged rule set must not repeat the injection.
        output = self.run_hook(
            {
                "session_id": "rules-session",
                "hook_event_name": "UserPromptSubmit",
                "cwd": cwd,
                "prompt": "Again.",
            },
            "copilot",
        )
        self.assertEqual(json.loads(output), {})

    def test_first_prompt_without_baseline_does_not_inject_rules(self):
        instructions = os.path.join(self.temp_dir.name, "copilot-instructions.md")
        with open(instructions, "w", encoding="utf-8") as handle:
            handle.write("# Rules\n")

        output = self.run_hook(
            {
                "session_id": "no-baseline-session",
                "hook_event_name": "UserPromptSubmit",
                "cwd": os.path.join("workspaces", "rules-demo"),
                "prompt": "Hello.",
            },
            "copilot",
        )
        self.assertEqual(json.loads(output), {})
        session = BOARD.load_state()["sessions"]["no-baseline-session"]
        self.assertIn("copilot-instructions", session["rulesSeen"])

    def test_post_tool_use_never_checks_rules(self):
        instructions = os.path.join(self.temp_dir.name, "copilot-instructions.md")
        with open(instructions, "w", encoding="utf-8") as handle:
            handle.write("# Rules version 1\n")
        cwd = os.path.join("workspaces", "rules-demo")
        self.run_hook(
            {
                "session_id": "tool-rules-session",
                "hook_event_name": "SessionStart",
                "cwd": cwd,
            },
            "copilot",
        )
        baseline = BOARD.load_state()["sessions"]["tool-rules-session"]["rulesSeen"]

        with open(instructions, "w", encoding="utf-8") as handle:
            handle.write("# Rules version 2\n")
        output = self.run_hook(
            {
                "session_id": "tool-rules-session",
                "hook_event_name": "PostToolUse",
                "cwd": cwd,
                "toolName": "read",
            },
            "copilot",
        )
        self.assertEqual(json.loads(output), {})
        session = BOARD.load_state()["sessions"]["tool-rules-session"]
        self.assertEqual(session["rulesSeen"], baseline)

    def test_git_source_change_is_reported_with_commit_log(self):
        repo = os.path.join(self.temp_dir.name, "standards-repo")
        os.makedirs(repo)

        def git(*args):
            subprocess.run(
                ["git", "-C", repo, *args],
                check=True,
                capture_output=True,
                text=True,
            )

        git("init", "-q")
        rule_file = os.path.join(repo, "RULE.md")
        with open(rule_file, "w", encoding="utf-8") as handle:
            handle.write("v1\n")
        git("add", ".")
        git(
            "-c",
            "user.email=board@test",
            "-c",
            "user.name=board",
            "commit",
            "-qm",
            "first rules",
        )

        config = {"sources": [{"name": "standarts", "type": "git", "path": repo}]}
        with open(
            os.path.join(self.temp_dir.name, "rules-watch.json"), "w", encoding="utf-8"
        ) as handle:
            json.dump(config, handle)

        cwd = os.path.join("workspaces", "rules-demo")
        self.run_hook(
            {
                "session_id": "git-rules-session",
                "hook_event_name": "SessionStart",
                "cwd": cwd,
            },
            "copilot",
        )
        self.assertIn(
            "standarts",
            BOARD.load_state()["sessions"]["git-rules-session"]["rulesSeen"],
        )

        with open(rule_file, "w", encoding="utf-8") as handle:
            handle.write("v2\n")
        git("add", ".")
        git(
            "-c",
            "user.email=board@test",
            "-c",
            "user.name=board",
            "commit",
            "-qm",
            "tighten the rules",
        )

        output = self.run_hook(
            {
                "session_id": "git-rules-session",
                "hook_event_name": "UserPromptSubmit",
                "cwd": cwd,
                "prompt": "Continue.",
            },
            "copilot",
        )
        context = json.loads(output)["additionalContext"]
        self.assertIn("Git kaynağı güncellendi: standarts", context)
        self.assertIn("tighten the rules", context)


if __name__ == "__main__":
    unittest.main()
