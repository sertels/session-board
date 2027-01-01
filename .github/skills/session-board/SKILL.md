---
name: session-board
description: Install, update, validate, and troubleshoot the Session Board for Copilot CLI and Claude Code sessions on Windows.
---

# Session Board

Use this skill when the user asks to install, update, or troubleshoot this
repository's Session Board, its terminal panel, or its session hooks.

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

## Install and validate

1. In Windows PowerShell, install dependencies with
   `python -m pip install -r requirements.txt` when needed.
2. Run `.\install.ps1` from the repository root to install the board components
   without overwriting existing user settings.
3. Run focused tests for the changed component. For the full suite, use
   `python -m unittest discover -s tests -v`.
4. Start a panel with `python "$HOME\copilot-panel.py" --cwd "<workspace>" --alias "<alias>"`.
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
- Windows installer: `install.ps1`.
- The panel reads local state from `$HOME\.copilot\dashboard-state.json`.
- Keep panel labels in English and preserve the distinct Copilot and Claude icons.
- Todo and Backlog are independently scrollable in the panel: `Tab` switches
  focus, arrows move by one item, and `PageUp`/`PageDown` move by a page.
