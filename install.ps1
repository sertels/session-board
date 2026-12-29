$ErrorActionPreference = "Stop"

$boardCliSource = Join-Path $PSScriptRoot "board\board_cli.py"
$statusLineSource = Join-Path $PSScriptRoot "board\statusline.py"
$bridgeSource = Join-Path $PSScriptRoot "bridge\copilot-bridge.py"
$panelSource = Join-Path $PSScriptRoot "panel\copilot-panel.py"
$copilotDirectory = Join-Path $HOME ".copilot"
$boardCliDestination = Join-Path $copilotDirectory "board_cli.py"
$statusLineDestination = Join-Path $copilotDirectory "statusline.py"
$bridgeDestination = Join-Path $HOME "copilot-bridge.py"
$panelDestination = Join-Path $HOME "copilot-panel.py"
$legacyExtension = Join-Path $copilotDirectory "extensions\session-board\extension.mjs"

if (-not (Test-Path -LiteralPath $boardCliSource -PathType Leaf)) {
    throw "Session-board CLI source not found: $boardCliSource"
}
if (-not (Test-Path -LiteralPath $panelSource -PathType Leaf)) {
    throw "Session-board panel source not found: $panelSource"
}
if (-not (Test-Path -LiteralPath $statusLineSource -PathType Leaf)) {
    throw "Session-board status-line source not found: $statusLineSource"
}
if (-not (Test-Path -LiteralPath $bridgeSource -PathType Leaf)) {
    throw "Session-board bridge source not found: $bridgeSource"
}

New-Item -ItemType Directory -Path $copilotDirectory -Force | Out-Null
Copy-Item -LiteralPath $boardCliSource -Destination $boardCliDestination -Force
Copy-Item -LiteralPath $statusLineSource -Destination $statusLineDestination -Force
Copy-Item -LiteralPath $panelSource -Destination $panelDestination -Force
Copy-Item -LiteralPath $bridgeSource -Destination $bridgeDestination -Force
if (Test-Path -LiteralPath $legacyExtension -PathType Leaf) {
    Remove-Item -LiteralPath $legacyExtension -Force
    Write-Host "Removed the legacy session-board extension."
}
Write-Host "Installed session-board CLI to $boardCliDestination"
Write-Host "Installed session-board panel to $panelDestination"
Write-Host "Installed session-board status line to $statusLineDestination"
Write-Host "Installed session-board bridge to $bridgeDestination"
