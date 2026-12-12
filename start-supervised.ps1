$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$script:childProcesses = @()
$script:stopRequested = $false

function Start-CmdWindow {
  param(
    [string]$Title,
    [string]$Command
  )

  Start-Process -FilePath 'cmd.exe' -ArgumentList '/k', "title $Title && $Command" -PassThru
}

function Start-WindowsTerminalWindow {
  param(
    [array]$Tabs
  )

  $tabCommands = foreach ($tab in $Tabs) {
    $title = $tab.Title.Replace('"', '""')
    $command = $tab.Command.Replace('"', '""')
    $startingDirectory = $tab.StartingDirectory.Replace('"', '""')
    "new-tab --title `"$title`" -d `"$startingDirectory`" cmd.exe /k `"$command`""
  }

  $argumentList = $tabCommands -join ' ; '
  try {
    return Start-Process -FilePath 'wt.exe' -ArgumentList $argumentList -PassThru
  } catch {
    return $null
  }
}

function Stop-ProcessTree {
  param([System.Diagnostics.Process]$Process)

  if ($null -eq $Process) {
    return
  }

  try {
    if (-not $Process.HasExited) {
      & taskkill /PID $Process.Id /T /F | Out-Null
    }
  } catch {
  }
}

$cancelHandler = [ConsoleCancelEventHandler]{
  param($sender, $args)
  $args.Cancel = $true
  $script:stopRequested = $true
}

[Console]::add_CancelKeyPress($cancelHandler)

try {
  Write-Host '==============================================='
  Write-Host '  AI Agent - Starting servers...'
  Write-Host '==============================================='
  Write-Host ''

  $backendCommand = 'python server.py'
  $frontendCommand = 'npm run dev'

  Write-Host '[1/2] Starting backend and frontend in Windows Terminal...'
  $terminalTabs = @(
    @{ Title = 'AI Backend'; Command = $backendCommand; StartingDirectory = $root },
    @{ Title = 'AI Frontend'; Command = $frontendCommand; StartingDirectory = (Join-Path $root 'web-ui') }
  )
  $terminalProcess = Start-WindowsTerminalWindow -Tabs $terminalTabs
  if ($terminalProcess) {
    $script:childProcesses += $terminalProcess
  } else {
    Write-Host '[warn] Windows Terminal was not available; falling back to separate cmd windows.'
    Write-Host '[1/2] Starting backend (python server.py)...'
    $script:childProcesses += Start-CmdWindow -Title 'AI Backend' -Command $backendCommand

    Start-Sleep -Seconds 2

    Write-Host '[2/2] Starting frontend (npm run dev)...'
    $script:childProcesses += Start-CmdWindow -Title 'AI Frontend' -Command $frontendCommand
  }

  Write-Host ''
  Write-Host 'All services are starting.'
  Write-Host '  Backend:  http://localhost:8001'
  Write-Host '  Frontend: http://localhost:3000'
  Write-Host ("  Chroma DB folder: file:///{0}/data/chroma_db" -f ($root -replace '\\', '/'))
  Write-Host '  Press Ctrl+C here to stop everything.'
  Write-Host ''

  while (-not $script:stopRequested) {
    $running = @($script:childProcesses | Where-Object { $_ -and -not $_.HasExited })
    if ($running.Count -eq 0) {
      break
    }
    Start-Sleep -Seconds 1
  }
}
finally {
  foreach ($proc in $script:childProcesses) {
    Stop-ProcessTree -Process $proc
  }

  [Console]::remove_CancelKeyPress($cancelHandler)
}
