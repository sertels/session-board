import argparse
import os
import shutil
import sys
import threading
import time

import msvcrt
import pywintypes
import win32file
import win32pipe
import winerror
from winpty import PtyProcess


WAKE_TEXT = "Gelen kutunda yeni mesaj var, kontrol et ve gereğini yap"
WAKE_IDLE_SECONDS = 2.0
READ_SIZE = 4096
MOUSE_TRACKING_MODES = {"1000", "1001", "1002", "1003", "1005", "1006", "1015", "1016"}
MOUSE_TRACKING_RESET = "\x1b[?1000;1001;1002;1003;1005;1006;1015;1016l"


def safe_alias(value):
    chars = []
    for char in str(value or ""):
        if char.isascii() and (char.isalnum() or char in "._-"):
            chars.append(char)
        else:
            chars.append("-")
    return "".join(chars).strip(".-_")[:80] or "session"


def pipe_path(alias):
    return r"\\.\pipe\copilot-" + safe_alias(alias)


def set_terminal_title(alias):
    sys.stdout.write("\x1b]0;" + safe_alias(alias) + "\x07")
    sys.stdout.flush()


def disable_terminal_mouse_tracking():
    sys.stdout.write(MOUSE_TRACKING_RESET)
    sys.stdout.flush()


def filter_mouse_tracking_modes(text, pending=""):
    text = pending + text
    output = []
    index = 0
    while index < len(text):
        if text[index] != "\x1b":
            output.append(text[index])
            index += 1
            continue
        if index + 1 >= len(text):
            return "".join(output), text[index:]
        if text[index + 1] != "[":
            output.append(text[index])
            index += 1
            continue

        final_index = index + 2
        while final_index < len(text) and not 0x40 <= ord(text[final_index]) <= 0x7E:
            final_index += 1
        if final_index >= len(text):
            if len(text) - index > 128:
                output.append(text[index])
                index += 1
                continue
            return "".join(output), text[index:]

        body = text[index + 2 : final_index]
        final = text[final_index]
        if final in "hl" and body.startswith("?") and body[1:].replace(";", "").isdigit():
            modes = body[1:].split(";")
            remaining = [mode for mode in modes if mode not in MOUSE_TRACKING_MODES]
            if len(remaining) != len(modes):
                if remaining:
                    output.append("\x1b[?" + ";".join(remaining) + final)
                index = final_index + 1
                continue

        output.append(text[index : final_index + 1])
        index = final_index + 1

    return "".join(output), ""


def read_output(process, alias, output_state, output_lock, stop_event):
    pending = ""
    while not stop_event.is_set():
        try:
            chunk = process.read(READ_SIZE)
        except EOFError:
            if pending:
                sys.stdout.write(pending)
                sys.stdout.flush()
            stop_event.set()
            return
        if chunk:
            with output_lock:
                output_state[0] = time.monotonic()
            visible, pending = filter_mouse_tracking_modes(chunk, pending)
            if visible:
                sys.stdout.write(visible)
            set_terminal_title(alias)
            sys.stdout.flush()


def pipe_server(alias, process, output_state, output_lock, write_lock, stop_event):
    name = pipe_path(alias)
    while not stop_event.is_set() and process.isalive():
        handle = None
        try:
            handle = win32pipe.CreateNamedPipe(
                name,
                win32pipe.PIPE_ACCESS_INBOUND,
                win32pipe.PIPE_TYPE_MESSAGE
                | win32pipe.PIPE_READMODE_MESSAGE
                | win32pipe.PIPE_WAIT,
                win32pipe.PIPE_UNLIMITED_INSTANCES,
                4096,
                4096,
                0,
                None,
            )
            try:
                win32pipe.ConnectNamedPipe(handle, None)
            except pywintypes.error as error:
                if error.winerror != winerror.ERROR_PIPE_CONNECTED:
                    raise
            _result, data = win32file.ReadFile(handle, 4096)
            if data and wait_until_idle(process, output_state, output_lock, stop_event):
                try:
                    submit_wake_prompt(process, output_state, output_lock, write_lock)
                except (EOFError, OSError):
                    if process.isalive():
                        raise
        except pywintypes.error as error:
            if not stop_event.is_set():
                print(f"\nSession-board pipe error ({name}): {error}", file=sys.stderr)
                time.sleep(0.25)
        finally:
            if handle is not None:
                try:
                    win32pipe.DisconnectNamedPipe(handle)
                except pywintypes.error:
                    pass
                win32file.CloseHandle(handle)


def terminal_key():
    value = msvcrt.getwch()
    if value in ("\x00", "\xe0"):
        extended = msvcrt.getwch()
        return {
            "H": "\x1b[A",
            "P": "\x1b[B",
            "M": "\x1b[C",
            "K": "\x1b[D",
            "G": "\x1b[H",
            "O": "\x1b[F",
            "S": "\x1b[3~",
            "I": "\x1b[5~",
            "Q": "\x1b[6~",
        }.get(extended, "")
    if value == "\x08":
        # Real terminals send DEL on Backspace; passing the raw Windows
        # BS byte through makes some TUI input stacks delete whole words.
        return "\x7f"
    return value


def requested_resize(process, last_size):
    size = shutil.get_terminal_size((80, 24))
    current = (size.lines, size.columns)
    if current != last_size[0]:
        process.setwinsize(current[0], current[1])
        last_size[0] = current


def wait_until_idle(process, output_state, output_lock, stop_event):
    while not stop_event.is_set() and process.isalive():
        with output_lock:
            idle = time.monotonic() - output_state[0] >= WAKE_IDLE_SECONDS
        if idle:
            return True
        stop_event.wait(0.1)
    return False


def submit_wake_prompt(process, output_state, output_lock, write_lock):
    with write_lock:
        process.write(WAKE_TEXT)
        time.sleep(0.05)
        process.write("\r")
    with output_lock:
        output_state[0] = time.monotonic()


def build_parser():
    parser = argparse.ArgumentParser(description="Run Copilot in a session-bound PTY bridge.")
    parser.add_argument("--alias", required=True, help="Local session alias and pipe suffix.")
    parser.add_argument("--cwd", default=os.getcwd(), help="Copilot working directory.")
    parser.add_argument("--session", help="Session ID to resume when no explicit flags are given.")
    parser.add_argument(
        "copilot_args",
        nargs=argparse.REMAINDER,
        help="Arguments passed to copilot.exe after --.",
    )
    return parser


def main():
    args = build_parser().parse_args()
    alias = safe_alias(args.alias)
    copilot_args = list(args.copilot_args)
    if copilot_args and copilot_args[0] == "--":
        copilot_args.pop(0)
    has_session_choice = any(
        arg == "--new" or arg == "--resume" or arg.startswith("--resume=")
        for arg in copilot_args
    )
    if args.session and not copilot_args and not has_session_choice:
        copilot_args.append("--resume=" + args.session)
    elif not args.session and not copilot_args:
        copilot_args.append("--name=" + alias)
    elif "--new" in copilot_args and not any(
        arg == "--name" or arg.startswith("--name=") for arg in copilot_args
    ):
        copilot_args.append("--name=" + alias)

    env = os.environ.copy()
    env["SESSION_BOARD_ALIAS"] = alias
    env["SESSION_BOARD_PIPE"] = pipe_path(alias)
    if args.session:
        env["SESSION_BOARD_SESSION_ID"] = args.session

    size = shutil.get_terminal_size((80, 24))
    set_terminal_title(alias)
    disable_terminal_mouse_tracking()
    process = PtyProcess.spawn(
        ["copilot.exe"] + copilot_args,
        cwd=args.cwd,
        env=env,
        dimensions=(size.lines, size.columns),
    )
    stop_event = threading.Event()
    output_lock = threading.Lock()
    write_lock = threading.Lock()
    output_state = [time.monotonic()]
    last_size = [(size.lines, size.columns)]

    output_thread = threading.Thread(
        target=read_output,
        args=(process, alias, output_state, output_lock, stop_event),
        daemon=True,
    )
    pipe_thread = threading.Thread(
        target=pipe_server,
        args=(alias, process, output_state, output_lock, write_lock, stop_event),
        daemon=True,
    )
    output_thread.start()
    pipe_thread.start()
    try:
        while process.isalive() and not stop_event.is_set():
            requested_resize(process, last_size)
            if msvcrt.kbhit():
                key = terminal_key()
                if key:
                    with write_lock:
                        process.write(key)
            else:
                time.sleep(0.02)
    except KeyboardInterrupt:
        with write_lock:
            if process.isalive():
                process.write("\x03")
        time.sleep(0.1)
    finally:
        stop_event.set()
        if process.isalive():
            process.close(force=True)
        output_thread.join(timeout=1)
        disable_terminal_mouse_tracking()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
