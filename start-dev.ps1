# start-dev.ps1 - one-shot launcher for AIArb dev environment.
#
#   backend : aiarb app --reload      (http://127.0.0.1:8088)
#   frontend: pnpm dev                (http://localhost:5173, /api -> :8088)
#
# Usage:
#   .\start-dev.ps1                 # start both
#   .\start-dev.ps1 -NoFrontend     # backend only
#   .\start-dev.ps1 -NoBackend      # frontend only
#
# Press Q to stop everything (child process trees are killed cleanly).

[CmdletBinding()]
param(
    [switch]$NoFrontend,
    [switch]$NoBackend
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }

$logDir = Join-Path $root "logs"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }

function Resolve-Tool {
    param([string]$Name, [string[]]$FallbackPaths)
    # Prefer real executables (.exe/.cmd/.bat); skip PowerShell wrappers
    # because Start-Process cannot launch a .ps1 directly.
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and $cmd.CommandType -eq "Application") {
        return $cmd.Source
    }
    foreach ($ext in @(".cmd", ".exe", ".bat")) {
        $alt = Get-Command "$Name$ext" -ErrorAction SilentlyContinue
        if ($alt -and $alt.Source) { return $alt.Source }
    }
    foreach ($p in $FallbackPaths) {
        foreach ($ext in @("", ".cmd", ".exe", ".bat")) {
            $candidate = "$p$ext"
            if (Test-Path $candidate) { return $candidate }
        }
    }
    throw "Required tool not found: $Name"
}

function Start-DevProcess {
    param(
        [string]$FilePath,
        [string[]]$Arguments,
        [string]$WorkDir,
        [string]$LogPrefix
    )
    $out = Join-Path $logDir "$LogPrefix.out.log"
    $err = Join-Path $logDir "$LogPrefix.err.log"
    $proc = Start-Process `
        -FilePath $FilePath `
        -ArgumentList $Arguments `
        -WorkingDirectory $WorkDir `
        -RedirectStandardOutput $out `
        -RedirectStandardError $err `
        -WindowStyle Hidden `
        -PassThru
    Write-Host ("[{0}] pid={1}  log: {2}" -f $LogPrefix, $proc.Id, $out) -ForegroundColor DarkGray
    return $proc
}

function Test-TcpPort {
    param([int]$Port, [int]$TimeoutMs = 200)
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $task = $client.ConnectAsync("127.0.0.1", $Port)
        if ($task.Wait($TimeoutMs) -and $client.Connected) {
            $client.Close()
            return $true
        }
        $client.Close()
    } catch { }
    return $false
}

function Wait-ForPort {
    param([int]$Port, [int]$TimeoutSec = 90)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-TcpPort -Port $Port) { return $true }
        Start-Sleep -Milliseconds 700
    }
    return $false
}

function Stop-ProcessTree {
    param([System.Diagnostics.Process]$Proc)
    if (-not $Proc) { return }
    try {
        if (-not $Proc.HasExited) {
            Stop-Process -Id $Proc.Id -Force -ErrorAction SilentlyContinue
        }
    } catch { }
    # uvicorn --reload and vite spawn children; kill the whole tree.
    & taskkill.exe /PID $Proc.Id /T /F *> $null
}

$backend = $null
$frontend = $null

try {
    if (-not $NoBackend) {
        $aiarb = Resolve-Tool -Name "aiarb" -FallbackPaths @(
            "D:\Program Files (x86)\Python\Scripts\aiarb.exe",
            "$env:LOCALAPPDATA\Programs\Python\Scripts\aiarb.exe"
        )
        $backend = Start-DevProcess `
            -FilePath $aiarb `
            -Arguments @("app", "--reload") `
            -WorkDir $root `
            -LogPrefix "dev-backend"
    }

    if (-not $NoFrontend) {
        $pnpm = Resolve-Tool -Name "pnpm" -FallbackPaths @(
            "D:\Program Files\node-v24.17.0-win-x64\pnpm.cmd",
            "$env:ProgramFiles\nodejs\pnpm.cmd"
        )
        $frontend = Start-DevProcess `
            -FilePath $pnpm `
            -Arguments @("dev") `
            -WorkDir (Join-Path $root "console") `
            -LogPrefix "dev-frontend"
    }

    Write-Host ""
    if (-not $NoBackend) {
        if (Wait-ForPort -Port 8088 -TimeoutSec 180) {
            Write-Host "[backend]  ready -> http://127.0.0.1:8088" -ForegroundColor Green
        } else {
            Write-Host "[backend]  still starting or failed to bind :8088 (see logs/dev-backend.err.log)" -ForegroundColor Yellow
        }
    }
    if (-not $NoFrontend) {
        if (Wait-ForPort -Port 5173 -TimeoutSec 120) {
            Write-Host "[frontend] ready -> http://localhost:5173" -ForegroundColor Green
        } else {
            Write-Host "[frontend] still starting or failed to bind :5173 (see logs/dev-frontend.err.log)" -ForegroundColor Yellow
        }
    }
    Write-Host ""
    Write-Host "Open http://localhost:5173  |  Press Q + Enter to stop (or close this window)." -ForegroundColor Cyan

    $interactive = $true
    try { $null = [Console]::KeyAvailable } catch { $interactive = $false }
    while ($true) {
        if ($interactive) {
            try {
                if ([Console]::KeyAvailable) {
                    $key = [Console]::ReadKey($true)
                    if ($key.Key -eq "Q") { break }
                }
            } catch {
                $interactive = $false
            }
        } else {
            # Non-interactive stdin (redirected/CI): idle until interrupted.
            Start-Sleep -Seconds 5
        }
        Start-Sleep -Milliseconds 100
    }
}
finally {
    Write-Host ""
    if ($frontend) { Stop-ProcessTree -Proc $frontend; Write-Host "[frontend] stopped" -ForegroundColor DarkGray }
    if ($backend)  { Stop-ProcessTree -Proc $backend;  Write-Host "[backend]  stopped" -ForegroundColor DarkGray }
}
