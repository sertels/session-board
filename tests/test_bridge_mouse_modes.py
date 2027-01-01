import importlib.util
from pathlib import Path
import unittest
from unittest import mock

BRIDGE_PATH = Path(__file__).resolve().parents[1] / "bridge" / "copilot-bridge.py"
SPEC = importlib.util.spec_from_file_location("session_board_bridge", BRIDGE_PATH)
BRIDGE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BRIDGE)


class MouseTrackingFilterTests(unittest.TestCase):
    def test_removes_mouse_modes_and_preserves_other_private_modes(self):
        source = "\x1b[?25;1000;1006htext\x1b[?1000;1006l"

        visible, pending = BRIDGE.filter_mouse_tracking_modes(source)

        self.assertEqual(visible, "\x1b[?25htext")
        self.assertEqual(pending, "")

    def test_preserves_non_mouse_modes(self):
        source = "\x1b[?2004htext\x1b[?25l"

        visible, pending = BRIDGE.filter_mouse_tracking_modes(source)

        self.assertEqual(visible, source)
        self.assertEqual(pending, "")

    def test_filters_modes_when_escape_sequences_cross_read_boundaries(self):
        source = "before\x1b[?1000;1006hafter\x1b[?2004h"
        expected = "beforeafter\x1b[?2004h"

        for split in range(len(source) + 1):
            with self.subTest(split=split):
                first, pending = BRIDGE.filter_mouse_tracking_modes(source[:split])
                second, pending = BRIDGE.filter_mouse_tracking_modes(source[split:], pending)

                self.assertEqual(first + second, expected)
                self.assertEqual(pending, "")


class TerminalKeyMappingTests(unittest.TestCase):
    def test_backspace_sends_terminal_del_byte(self):
        with mock.patch.object(BRIDGE.msvcrt, "getwch", return_value="\x08"):
            self.assertEqual(BRIDGE.terminal_key(), "\x7f")

    def test_plain_characters_pass_through(self):
        with mock.patch.object(BRIDGE.msvcrt, "getwch", return_value="a"):
            self.assertEqual(BRIDGE.terminal_key(), "a")

    def test_extended_keys_map_to_escape_sequences(self):
        with mock.patch.object(BRIDGE.msvcrt, "getwch", side_effect=["\xe0", "H"]):
            self.assertEqual(BRIDGE.terminal_key(), "\x1b[A")
        with mock.patch.object(BRIDGE.msvcrt, "getwch", side_effect=["\xe0", "S"]):
            self.assertEqual(BRIDGE.terminal_key(), "\x1b[3~")


if __name__ == "__main__":
    unittest.main()
