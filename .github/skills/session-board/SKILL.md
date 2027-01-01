---
name: session-board
description: Install, update, validate, and troubleshoot the Session Board for Copilot CLI and Claude Code sessions on Windows.
---

# Session Board

Use this skill when the user asks to install, update, or troubleshoot this
repository's Session Board, its terminal panel, or its session hooks.

## Menu mode

`/session-board` is this skill's slash command. When invoked with no argument
or with `menu`/`help`, show the action menu below and ask the user which
action to run. When invoked with a subcommand, run that action directly:

| Subcommand | Action |
| --- | --- |
| `status` | Show the current session's task, todos, backlog, and running sessions |
| `todos` | Update the current session's todo list (`update --todos`) |
| `backlog` | Update the current session's backlog (`update --backlog`) |
| `send` | Queue a message for another session by alias (`send`) |
| `export` | Export the work snapshot to `docs/handoff.md` (`export-state`) |
| `import` | Import `docs/handoff.md` into the current session (`import-state`) |
| `panel` | Refresh the panel in the active tab (see Install and validate) |
| `install` | Run the installer and sync the installed copies |

All actions run `python "$HOME\.copilot\board_cli.py" <command>`. For
`status`, read `$HOME\.copilot\dashboard-state.json` locally and print a short
summary; never publish its contents.

## Operating rules

- Work from this repository and inspect its current files before changing anything.
- Preserve existing Copilot and Claude settings, PowerShell profile content, user
  state, and running CLI sessions.
- Treat `$HOME\.copilot\dashboard-state.json` and all user profile files as
  private machine-local data. Never copy them into the repository or publish them.
- Do not change GitHub repository visibility or publish a release unless the user
  explicitly requests that action.
- Never select another Windows Terminal tab just to find a panel. Only refresh a
  panel in the already active tab; if its tab is not active, leave it untouched.
- Refresh panels of other projects only when the user explicitly asks. Stop the
  old panel process through its own `--shutdown-file` (never kill the parent
  shell), then start the replacement in a new tab for that project with
  `wt -w 0 new-tab --startingDirectory "<project>" --title "<alias>" python
  "$HOME\copilot-panel.py" --cwd "<project>" --alias "<alias>" --shutdown-file
  "<temp-path>.stop"`. Never stack another project's panel into the active tab
  and never switch the user's active tab as part of the refresh.
- After starting any panel, verify placement: find the new `copilot-panel.py`
  process, confirm its parent is the intended Windows Terminal window, and
  confirm no extra window or tab appeared. If it landed in the wrong place,
  stop that panel via its shutdown file and retry; do not leave duplicates.
- Never run `wt --help`, `wt <command> --help`, or unverified `wt` subcommands from
  an agent tool: they open a new Windows Terminal window. Use only action commands
  such as `wt -w 0 split-pane`. There is no `wt close-pane` command; panes can only
  be closed by the user with `Ctrl+Shift+W`.

## Install and validate

1. In Windows PowerShell, install dependencies with
   `python -m pip install -r requirements.txt` when needed.
2. Run `python install.py` from the repository root to install the board components
   without overwriting existing user settings.
   When enabling item IDs on existing data, run
   `python "$HOME\.copilot\board_cli.py" migrate-ids` once to backfill them.
3. Run focused tests for the changed component. For the full suite, use
   `python -m unittest discover -s tests -v`.
4. Start the panel in the already-active tab. Default to a right-side pane:
   `wt -w 0 split-pane -V -s 0.38 --startingDirectory "<workspace>" --title "<alias>" python "$HOME\copilot-panel.py" --cwd "<workspace>" --alias "<alias>"`.
   If the user asks for the panel below, use `-H` instead of `-V`. In Windows
   Terminal, `-V` splits left/right and `-H` splits top/bottom. Do not change
   tabs to launch the panel.
5. Verify the panel process and its terminal pane. Do not terminate the parent
   Copilot or Claude process when restarting a stale panel.
6. To refresh an existing panel, close only its old panel pane with
   `Ctrl+Shift+W` before starting the replacement. `Ctrl+C` can stop Python but
   leave an empty PowerShell pane behind. Confirm the tab has exactly one main
   pane and one panel pane afterward. Start the replacement in that same active
   tab; do not activate or switch to another tab as part of the refresh.

## Project conventions

- Panel source: `panel\copilot-panel.py`.
- Hook and state CLI: `board\board_cli.py`.
- Windows installer: `install.py` (Python; the former `install.ps1` was replaced).
- The panel reads local state from `$HOME\.copilot\dashboard-state.json`.
- Keep panel labels in English and preserve the distinct Copilot and Claude icons.
- Todo and Backlog share immutable per-session numeric IDs, displayed as `[01]`;
  moving an item between those lists keeps the same ID.
- Todo/Backlog and Messages/Inbox use an adaptive layout by default: stacked in
  narrow panels, side by side in wide panels. When starting the panel, use
  `--list-layout auto|stacked|columns` to choose automatic or fixed placement.
- `Tab` cycles Todo, Backlog, Recent Messages, and Inbox; arrows select rows,
  and `PageUp`/`PageDown` move five rows. `Enter` opens the selected row's full
  details; arrows and page keys scroll the details, and `Esc` returns to the
  board.
- Panel placement defaults to the right; use the bottom placement only when
  requested.
