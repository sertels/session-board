# Session Board

A local Windows Terminal dashboard for GitHub Copilot CLI and Claude Code
sessions. It tracks each session's current task, todos, backlog, recent prompts,
and unread inbox messages.

![Session Board panel preview](docs/images/session-board-preview.svg)

## Features

- Opens a right-side panel by default, with an optional bottom placement.
- Marks the session attached to the current panel with a green `▶`.
- Assigns stable, per-session IDs displayed as `[01]` and shared by Todo and
  Backlog, so moving an item between lists does not change its ID.
- Stacks Todo and Backlog in narrow panels and shows them side by side when
  wide; Messages and Inbox follow the same layout. Use
  `--list-layout auto|stacked|columns` to override it.
- Shows full Todo, Backlog, Inbox, and recent-message text in a detail view.
  `Tab` cycles lists, arrows select rows, `PageUp`/`PageDown` move five rows,
  `Enter` opens details, and `Esc` returns to the board.
- Gives Todo and Backlog more panel height and lets you scroll each list
  independently.
- Auto-cleans completed Todo items from the panel list; the Todo header keeps
  a `· N done` count so finished work is still visible at a glance.
- Resumes the latest Copilot session associated with the current workspace when
  `copilot` is run without arguments.
- Displays Copilot and Claude Code sessions with distinct icons.
- Queues messages between session aliases and wakes an available Copilot
  session through its local PTY bridge.
- Re-injects changed instruction content into active sessions through hooks,
  closing the restart gap for rule updates (see Live rule updates).
- Stores dashboard state on the local machine, not in the repository.

## Install

From the repository directory in PowerShell:

```powershell
python -m pip install -r requirements.txt
python install.py
```

The installer installs the board CLI, status line, PTY bridge, and panel into
your user profile. It preserves existing Copilot and Claude Code settings and
PowerShell profile content, and adds only the Session Board hooks it needs. It
does not modify `config.json` or replace a different custom status line.
Run `python "$HOME\.copilot\board_cli.py" migrate-ids` once after upgrading to
backfill IDs on existing Todo and Backlog items; later updates preserve IDs.
`board_cli.py update --task "..."` keeps the current Todo and Backlog lists
when `--todos`/`--backlog` are omitted; pass `"[]"` explicitly to clear one.

Open a new PowerShell window, or reload the current profile once:

```powershell
. $PROFILE
```

Then go to a workspace and start Copilot:

```powershell
copilot
```

The wrapper resumes the most recently updated session for that workspace, when
one exists, and opens a matching Windows Terminal panel. When Copilot exits
normally, its panel closes as well. If the workspace has no saved session, a
new session starts.

When a session starts in a workspace that already has Session Board history,
the board hands the work over: the current task, Todo list, and Backlog (with
their stable item IDs) are copied from the most recent previous session in
that folder, and the older sessions in the same folder are marked closed so
the panel does not show stale duplicates. The handoff happens once, when the
new session is still empty.

### Shared handoff file

The board state itself stays machine-local, but a work snapshot can be shared
through the repository. From the repository root, export the current task,
pending todos, and backlog to `docs/handoff.md`:

```powershell
python "$HOME\.copilot\board_cli.py" export-state
```

The header carries only the snapshot timestamp; every open item is tagged with
the machine and session that wrote it (`- [ ] [03] Ship release
(sertel-pc · session-board)`), so multiple developers can see who wrote each
line. Completed items are dropped. On another machine, clone the repository
and import the snapshot into the current session:

```powershell
python "$HOME\.copilot\board_cli.py" import-state
```

Import keeps stable item IDs and writer tags, and merges with the lists
already in the session. Use `--out`/`--file` to point at a different path,
and `--session` to target a specific session.

## Claude Code

If Claude Code is installed or its settings file exists, the installer adds
Session Board's `SessionStart`, `UserPromptSubmit`, `PostToolUse`, and
`SessionEnd` hooks to `%USERPROFILE%\.claude\settings.json` while preserving
existing hooks. Claude sessions appear separately from Copilot sessions with
their own icon and alias. Restart Claude Code sessions that were already open
during installation so they load the new hooks.

## Session messaging

Send a message to another session by alias:

```powershell
python "$HOME\.copilot\board_cli.py" send --target "shop-demo" --msg "Please review the latest changes."
```

Messages are queued in the recipient's local inbox. If its Copilot PTY bridge
is running, the bridge sends a short wake prompt when the PTY is available.
Copilot's `userPromptSubmitted` hook adds unread messages to model context and
marks them as read. A successful pipe write alone does not guarantee that the
message was delivered to or processed by the model. If the bridge is not
running, the message remains queued for a later session start or prompt.

The PTY bridge suppresses terminal mouse-tracking modes so text selection works
in Windows Terminal. Mouse interaction inside the Copilot TUI is consequently
disabled while the bridge is active. It also maps the Windows Backspace key to
the terminal DEL byte (`\x7f`) so the Copilot TUI deletes a single character
instead of a whole word.

## Live rule updates

Instruction content that changes while a session is running normally requires
a restart, because Copilot and Claude Code load `copilot-instructions.md` at
session start. The Session Board hook closes this gap for rule content: on
`sessionStart` it records a fingerprint of the watched rule sources, and on
every `userPromptSubmitted` it compares the fingerprints. When a source
changed since the session started, the hook injects the current content into
the model context once, so the active session follows the new rules without a
restart.

By default the hook watches `%USERPROFILE%\.copilot\copilot-instructions.md`.
Additional sources can be declared in
`%USERPROFILE%\.copilot\rules-watch.json`:

```json
{
  "sources": [
    {
      "name": "standarts",
      "type": "git",
      "path": "C:\\git\\standarts"
    }
  ]
}
```

`type` is `file` (the content hash is watched; a change injects the full new
content) or `git` (the repository `HEAD` is watched; a change injects a
notice with the new commit list). Missing or unreadable sources are skipped,
so a broken entry never fails a hook event.

Hook registration changes (new hooks in `settings.json`) still require a
session restart; only rule content is refreshed live.

## Local data and privacy

Session state and aliases are stored in
`%USERPROFILE%\.copilot\dashboard-state.json`. Copilot hooks are configured in
`%USERPROFILE%\.copilot\settings.json`; the installer preserves your existing
settings. User-specific state, virtual environments, and credentials should
remain local and must not be added to this repository.

## Security reporting

Report vulnerabilities through GitHub's private vulnerability reporting feature.
See [SECURITY.md](SECURITY.md) for the disclosure policy.

## Install on another computer

1. Clone the public repository:

   ```powershell
   git clone https://github.com/sertels/session-board.git
   cd session-board
   ```
2. Install dependencies:

   ```powershell
   python -m pip install -r requirements.txt
   ```
3. Run `python install.py` from the repository directory.
4. Open a new PowerShell window, go to a workspace, and run `copilot`.

## Copilot CLI skill

The installer copies the project skill from
`.github/skills/session-board/SKILL.md` into
`%USERPROFILE%\.copilot\skills\session-board\SKILL.md`. This makes it available
across workspaces as the `/session-board` slash command. It provides
repository-specific install, update, and troubleshooting guidance, including a
safe panel refresh that does not switch Windows Terminal tabs. The installer
updates its own unchanged skill copy and preserves a personalized existing skill.

## Tests

After installing dependencies, run:

```powershell
python -m unittest discover -s tests -v
```

## License

MIT. See [LICENSE](LICENSE).
