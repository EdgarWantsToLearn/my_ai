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

function Stop-ChromaContainer {
  try {
    & docker stop my_ai_chroma 2>$null | Out-Null
  } catch {
  }

  try {
    & docker rm -f my_ai_chroma 2>$null | Out-Null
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

  Write-Host '[0/4] Starting Chroma server (Docker)...'
  Stop-ChromaContainer

  $chromaDataDir = Join-Path $root 'data\chroma_db'
  if (-not (Test-Path $chromaDataDir)) {
    New-Item -ItemType Directory -Force -Path $chromaDataDir | Out-Null
  }

  $dockerPath = ($chromaDataDir -replace '\\', '/')
  & docker run -d --name my_ai_chroma --rm -p 8000:8000 -v "${dockerPath}:/data" chromadb/chroma:latest | Out-Null

  $backendCommand = 'uvicorn server:app --host 0.0.0.0 --port 8001 --reload'
  $frontendCommand = 'npm run dev'
  $adminCommand = 'npm run dev'
  $chromaLogsCommand = 'docker logs -f my_ai_chroma'

  Write-Host '[1/4] Starting backend, frontend, Chroma logs, and admin UI in Windows Terminal...'
  $terminalTabs = @(
    @{ Title = 'AI Backend'; Command = $backendCommand; StartingDirectory = $root },
    @{ Title = 'AI Frontend'; Command = $frontendCommand; StartingDirectory = (Join-Path $root 'web-ui') },
    @{ Title = 'Chroma Server'; Command = $chromaLogsCommand; StartingDirectory = $root },
    @{ Title = 'Chroma Admin'; Command = $adminCommand; StartingDirectory = (Join-Path $root 'chromadb-admin') }
  )
  $terminalProcess = Start-WindowsTerminalWindow -Tabs $terminalTabs
  if ($terminalProcess) {
    $script:childProcesses += $terminalProcess
  } else {
    Write-Host '[warn] Windows Terminal was not available; falling back to separate cmd windows.'
    Write-Host '[1/4] Starting backend (uvicorn server:app)...'
    $script:childProcesses += Start-CmdWindow -Title 'AI Backend' -Command $backendCommand

    Start-Sleep -Seconds 2

    Write-Host '[2/4] Starting frontend (npm run dev)...'
    $script:childProcesses += Start-CmdWindow -Title 'AI Frontend' -Command $frontendCommand

    Write-Host '[3/4] Starting Chroma server logs...'
    $script:childProcesses += Start-CmdWindow -Title 'Chroma Server' -Command $chromaLogsCommand

    Write-Host '[4/4] Starting Chroma admin UI (Next.js)...'
    $script:childProcesses += Start-CmdWindow -Title 'Chroma Admin' -Command $adminCommand
  }

  Write-Host ''
  Write-Host 'All services are starting.'
  Write-Host '  Backend:  http://localhost:8001'
  Write-Host '  Frontend: http://localhost:3000'
  Write-Host ("  Chroma DB folder: file:///{0}/data/chroma_db" -f ($root -replace '\\', '/'))
  Write-Host '  Chroma server:    http://localhost:8000'
  Write-Host '  Chroma admin UI:   http://localhost:3001'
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

  Stop-ChromaContainer
  [Console]::remove_CancelKeyPress($cancelHandler)
}
