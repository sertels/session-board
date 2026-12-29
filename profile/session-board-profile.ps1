function Get-CopilotResumeSessionId {
  param([Parameter(Mandatory)][string]$WorkingDirectory)

  $normalizePath = {
    param([string]$Path)
    $value = [Environment]::ExpandEnvironmentVariables($Path.Trim()).Trim('"').Trim("'")
    [regex]::Replace($value, '[\\/]+$', '')
  }
  $wantedPath = & $normalizePath $WorkingDirectory
  $sessionRoot = Join-Path $HOME ".copilot\session-state"
  if (-not (Test-Path -LiteralPath $sessionRoot -PathType Container)) {
    return $null
  }

  $sessionCandidates = @(
    foreach ($directory in Get-ChildItem -LiteralPath $sessionRoot -Directory -ErrorAction SilentlyContinue) {
      $workspaceFile = Join-Path $directory.FullName "workspace.yaml"
      if (-not (Test-Path -LiteralPath $workspaceFile -PathType Leaf)) {
        continue
      }

      $contents = Get-Content -LiteralPath $workspaceFile -Raw
      $idMatch = [regex]::Match($contents, '(?m)^\s*id:\s*(?<value>.*?)\s*$')
      $cwdMatch = [regex]::Match($contents, '(?m)^\s*cwd:\s*(?<value>.*?)\s*$')
      if (-not $idMatch.Success -or -not $cwdMatch.Success) {
        continue
      }

      $sessionId = $idMatch.Groups["value"].Value.Trim().Trim('"').Trim("'")
      $sessionPath = & $normalizePath $cwdMatch.Groups["value"].Value
      if ($sessionId -and [string]::Equals(
        $sessionPath,
        $wantedPath,
        [StringComparison]::OrdinalIgnoreCase
      )) {
        [pscustomobject]@{
          SessionId = $sessionId
          LastWriteTime = (Get-Item -LiteralPath $workspaceFile).LastWriteTime
        }
      }
    }
  )

  $latest = $sessionCandidates | Sort-Object LastWriteTime -Descending | Select-Object -First 1
  if ($latest) {
    return $latest.SessionId
  }
  return $null
}

function Start-CopilotSessionBoardPanel {
  param(
    [string]$SessionId,
    [Parameter(Mandatory)][string]$WorkingDirectory,
    [string]$ShutdownFile,
    [switch]$Force
  )

  if (-not $env:WT_SESSION) {
    Write-Warning "Session Board panel can only split a Windows Terminal window."
    return
  }
  if (-not $Force -and $env:SESSION_BOARD_PANEL_STARTED -eq $env:WT_SESSION) {
    return
  }

  $panelPath = Join-Path $HOME "copilot-panel.py"
  if (-not (Test-Path -LiteralPath $panelPath -PathType Leaf)) {
    throw "Session Board panel not found: $panelPath"
  }
  $python = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue |
    Select-Object -First 1
  if (-not $python) {
    throw "Could not find python.exe on PATH."
  }
  $terminal = Get-Command wt.exe -CommandType Application -ErrorAction SilentlyContinue |
    Select-Object -First 1
  if (-not $terminal) {
    Write-Warning "Windows Terminal command wt.exe is unavailable."
    return
  }

  $alias = [regex]::Replace((Split-Path -Leaf $WorkingDirectory), '[^A-Za-z0-9._-]', '-')
  $alias = [regex]::Replace($alias, '^[._-]+|[._-]+$', '')
  if (-not $alias) {
    $alias = "session"
  }
  $pythonLiteral = "'" + $python.Source.Replace("'", "''") + "'"
  $panelLiteral = "'" + $panelPath.Replace("'", "''") + "'"
  $directoryLiteral = "'" + $WorkingDirectory.Replace("'", "''") + "'"
  $aliasLiteral = "'" + $alias.Replace("'", "''") + "'"
  $childCommand = "& $pythonLiteral $panelLiteral --cwd $directoryLiteral --alias $aliasLiteral"
  if ($ShutdownFile) {
    $shutdownLiteral = "'" + $ShutdownFile.Replace("'", "''") + "'"
    $childCommand += " --shutdown-file $shutdownLiteral"
  }
  $encodedCommand = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($childCommand))
  $terminalArguments = @(
    "-w", "0",
    "split-pane", "-V",
    "--size", "0.42",
    "--title", $alias,
    "--suppressApplicationTitle",
    "--startingDirectory", $WorkingDirectory,
    "pwsh.exe", "-EncodedCommand", $encodedCommand
  )
  & $terminal.Source @terminalArguments
  if ($LASTEXITCODE -ne 0) {
    throw "Could not open the Session Board split pane."
  }
  $env:SESSION_BOARD_PANEL_STARTED = $env:WT_SESSION
}

function Resolve-CopilotPanelSession {
  param([Parameter(Mandatory)][string]$Identifier)

  $statePath = Join-Path $HOME ".copilot\dashboard-state.json"
  if (-not (Test-Path -LiteralPath $statePath -PathType Leaf)) {
    return $null
  }
  $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
  foreach ($alias in $state.aliases.PSObject.Properties) {
    if ($alias.Name -ieq $Identifier) {
      $session = $state.sessions.PSObject.Properties |
        Where-Object { $_.Name -ieq [string]$alias.Value } |
        Select-Object -First 1
      return [pscustomobject]@{
        SessionId = [string]$alias.Value
        WorkingDirectory = [string]$session.Value.workingDirectory
      }
    }
  }
  foreach ($session in $state.sessions.PSObject.Properties) {
    if ($session.Name -ieq $Identifier) {
      return [pscustomobject]@{
        SessionId = $session.Name
        WorkingDirectory = [string]$session.Value.workingDirectory
      }
    }
  }
  return $null
}

function session-board {
  param(
    [string]$Session,
    [switch]$Force
  )

  $workingDirectory = (Get-Location).Path
  $sessionId = $null
  if ($Session) {
    $identity = Resolve-CopilotPanelSession -Identifier $Session
    if (-not $identity) {
      throw "No session ID or alias named '$Session' was found."
    }
    $sessionId = $identity.SessionId
    if ($identity.WorkingDirectory) {
      $workingDirectory = $identity.WorkingDirectory
    }
  } else {
    $sessionId = Get-CopilotResumeSessionId -WorkingDirectory $workingDirectory
  }
  Start-CopilotSessionBoardPanel `
    -SessionId $sessionId `
    -WorkingDirectory $workingDirectory `
    -Force:$Force
}

function copilot {
  $workingDirectory = (Get-Location).Path
  $alias = [regex]::Replace((Split-Path -Leaf $workingDirectory), '[^A-Za-z0-9._-]', '-')
  $alias = [regex]::Replace($alias, '^[._-]+|[._-]+$', '')
  if (-not $alias) {
    $alias = "session"
  }
  if ($env:WT_SESSION) {
    $Host.UI.RawUI.WindowTitle = $alias
  }

  $sessionId = $null
  if ($args.Count -eq 0) {
    $sessionId = Get-CopilotResumeSessionId -WorkingDirectory $workingDirectory
  } else {
    for ($index = 0; $index -lt $args.Count; $index++) {
      if ($args[$index] -match "^--resume=(.+)$") {
        $sessionId = $Matches[1]
        break
      }
      if ($args[$index] -eq "--resume" -and $index + 1 -lt $args.Count) {
        $sessionId = [string]$args[$index + 1]
        break
      }
    }
  }

  $shutdownFile = Join-Path $env:TEMP ("session-board-panel-" + [guid]::NewGuid().ToString("N") + ".stop")
  try {
    Start-CopilotSessionBoardPanel `
      -SessionId $sessionId `
      -WorkingDirectory $workingDirectory `
      -ShutdownFile $shutdownFile `
      -Force

    $bridgePath = Join-Path $HOME "copilot-bridge.py"
    if (-not (Test-Path -LiteralPath $bridgePath -PathType Leaf)) {
      throw "Session Board bridge not found: $bridgePath"
    }
    $python = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue |
      Select-Object -First 1
    if (-not $python) {
      throw "Could not find python.exe on PATH."
    }

    $bridgeArguments = @($bridgePath, "--alias", $alias, "--cwd", $workingDirectory)
    if ($sessionId) {
      $bridgeArguments += @("--session", $sessionId)
    }
    $bridgeArguments += "--"
    if ($args.Count -gt 0) {
      $bridgeArguments += $args
    }
    & $python.Source @bridgeArguments
  }
  finally {
    if ($env:WT_SESSION) {
      [System.IO.File]::WriteAllText($shutdownFile, "")
      Start-Sleep -Milliseconds 750
      if (Test-Path -LiteralPath $shutdownFile) {
        Remove-Item -LiteralPath $shutdownFile -Force
      }
    }
    Remove-Item Env:SESSION_BOARD_PANEL_STARTED -ErrorAction SilentlyContinue
  }
}
