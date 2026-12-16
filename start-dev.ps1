# start-dev.ps1 - one-shot launcher for AIArb dev environment.
#
#   backend : aiarb app --reload      (http://127.0.0.1:8088)
#   frontend: pnpm dev                (http://localhost:5173, /api -> :8088)
#
# Both services open in their OWN visible console windows so their live CLI
# output stays readable; this window only supervises them (readiness + stop).
#
# Usage:
#   .\start-dev.ps1                       # start both, press Q to stop
#   .\start-dev.ps1 -NoFrontend           # backend only
#   .\start-dev.ps1 -NoBackend            # frontend only
#   .\start-dev.ps1 -TimeoutSec 60        # smoke test: auto-stop after 60s
#
# Press Q in this window to stop everything cleanly: every service window and
# its child processes are killed. Closing this window with the X button may
# leave the service windows running - press Q instead.

[CmdletBinding()]
param(
    [switch]$NoFrontend,
    [switch]$NoBackend,
    [int]$TimeoutSec = 0
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }

$logDir = Join-Path $root "logs"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }

# ---------------------------------------------------------------------------
# Launch helper.
#
# `Start-Process`/`start` detach and hide the real PID of the spawned console,
# which makes reliable cleanup impossible (and WINDOWTITLE filters are
# unreliable when Windows Terminal hosts the consoles). Instead call
# CreateProcess directly with CREATE_NEW_CONSOLE: the service gets its own
# visible console window and we receive the exact PID of the wrapper process.
# ---------------------------------------------------------------------------
if (-not ("DevLauncher" -as [type])) {
    $createProcessCs = @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;

public static class DevLauncher
{
    [StructLayout(LayoutKind.Sequential)]
    public struct STARTUPINFO
    {
        public int cb;
        public IntPtr lpReserved;
        public IntPtr lpDesktop;
        public IntPtr lpTitle;
        public int dwX;
        public int dwY;
        public int dwXSize;
        public int dwYSize;
        public int dwXCountChars;
        public int dwYCountChars;
        public int dwFillAttribute;
        public int dwFlags;
        public short wShowWindow;
        public short cbReserved2;
        public IntPtr lpReserved2;
        public IntPtr hStdInput;
        public IntPtr hStdOutput;
        public IntPtr hStdError;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct PROCESS_INFORMATION
    {
        public IntPtr hProcess;
        public IntPtr hThread;
        public int dwProcessId;
        public int dwThreadId;
    }

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool CreateProcess(
        string lpApplicationName,
        StringBuilder lpCommandLine,
        IntPtr lpProcessAttributes,
        IntPtr lpThreadAttributes,
        bool bInheritHandles,
        uint dwCreationFlags,
        IntPtr lpEnvironment,
        string lpCurrentDirectory,
        ref STARTUPINFO lpStartupInfo,
        out PROCESS_INFORMATION lpProcessInformation);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr hObject);

    private const uint CREATE_NEW_CONSOLE = 0x00000010;

    public static int Launch(string commandLine, string workingDirectory)
    {
        STARTUPINFO si = new STARTUPINFO();
        si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
        PROCESS_INFORMATION pi;
        bool ok = CreateProcess(
            null,
            new StringBuilder(commandLine),
            IntPtr.Zero,
            IntPtr.Zero,
            false,
            CREATE_NEW_CONSOLE,
            IntPtr.Zero,
            workingDirectory,
            ref si,
            out pi);
        if (!ok)
        {
            throw new Win32Exception(Marshal.GetLastWin32Error());
        }
        CloseHandle(pi.hProcess);
        CloseHandle(pi.hThread);
        return pi.dwProcessId;
    }
}
'@
    Add-Type -TypeDefinition $createProcessCs -Language CSharp -ErrorAction Stop
}

function Resolve-Tool {
    param([string]$Name, [string[]]$FallbackPaths)
    # Prefer real executables (.exe/.cmd/.bat); skip PowerShell wrappers
    # because they cannot be launched directly.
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

function Write-CmdFile {
    param([string]$Path, [string[]]$Lines)
    # UTF-8 without BOM: keeps non-ASCII paths intact and stays cmd.exe friendly.
    $text = ($Lines -join "`r`n") + "`r`n"
    [System.IO.File]::WriteAllText($Path, $text, (New-Object System.Text.UTF8Encoding($false)))
}

function New-ServiceScript {
    param(
        [string]$ServiceName,
        [string]$Title,
        [string]$WorkDir,
        [string]$ExePath,
        [string]$ExeArgs
    )
    # This batch file OWNS the visible console window: it sets the title, runs
    # the service and pauses after exit so failures stay readable.
    $path = Join-Path $logDir ".dev-$ServiceName-$runTag.cmd"
    $lines = @(
        '@echo off',
        ('title {0}' -f $Title),
        ('cd /d "{0}"' -f $WorkDir),
        ('"{0}" {1}' -f $ExePath, $ExeArgs),
        'echo.',
        ('echo [{0} exited with code %ERRORLEVEL%] Press any key to close this window.' -f $ServiceName),
        'pause >nul'
    )
    Write-CmdFile -Path $path -Lines $lines
    return $path
}

function Start-InNewConsole {
    param([string]$ScriptPath, [string]$WorkDir)
    $cmdExe = Join-Path $env:WINDIR "System32\cmd.exe"
    $commandLine = '"{0}" /c "{1}"' -f $cmdExe, $ScriptPath
    return [DevLauncher]::Launch($commandLine, $WorkDir)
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

# Unique tag per run, baked into window titles and script file names.
$runTag = -join ((48..57) + (97..122) | Get-Random -Count 6 | ForEach-Object { [char]$_ })
$services = [System.Collections.Generic.List[object]]::new()

try {
    if (-not $NoBackend) {
        $aiarb = Resolve-Tool -Name "aiarb" -FallbackPaths @(
            "D:\Program Files (x86)\Python\Scripts\aiarb.exe",
            "$env:LOCALAPPDATA\Programs\Python\Scripts\aiarb.exe"
        )
        $title = "AIArb-Backend-$runTag"
        $script = New-ServiceScript `
            -ServiceName "backend" `
            -Title $title `
            -WorkDir $root `
            -ExePath $aiarb `
            -ExeArgs "app --reload"
        $procId = Start-InNewConsole -ScriptPath $script -WorkDir $root
        $services.Add([pscustomobject]@{ Name = "backend"; Title = $title; Pid = $procId; Script = $script })
        Write-Host "[backend]  console window '$title' started (pid $procId)" -ForegroundColor DarkGray
    }

    if (-not $NoFrontend) {
        $pnpm = Resolve-Tool -Name "pnpm" -FallbackPaths @(
            "D:\Program Files\node-v24.17.0-win-x64\pnpm.cmd",
            "$env:ProgramFiles\nodejs\pnpm.cmd"
        )
        $title = "AIArb-Frontend-$runTag"
        $script = New-ServiceScript `
            -ServiceName "frontend" `
            -Title $title `
            -WorkDir (Join-Path $root "console") `
            -ExePath $pnpm `
            -ExeArgs "dev"
        $procId = Start-InNewConsole -ScriptPath $script -WorkDir (Join-Path $root "console")
        $services.Add([pscustomobject]@{ Name = "frontend"; Title = $title; Pid = $procId; Script = $script })
        Write-Host "[frontend] console window '$title' started (pid $procId)" -ForegroundColor DarkGray
    }

    Write-Host ""
    if (-not $NoBackend) {
        if (Wait-ForPort -Port 8088 -TimeoutSec 180) {
            Write-Host "[backend]  ready -> http://127.0.0.1:8088" -ForegroundColor Green
        } else {
            Write-Host "[backend]  did not bind :8088 in time - check its console window" -ForegroundColor Yellow
        }
    }
    if (-not $NoFrontend) {
        if (Wait-ForPort -Port 5173 -TimeoutSec 120) {
            Write-Host "[frontend] ready -> http://localhost:5173" -ForegroundColor Green
        } else {
            Write-Host "[frontend] did not bind :5173 in time - check its console window" -ForegroundColor Yellow
        }
    }
    Write-Host ""
    Write-Host "Open http://localhost:5173  |  Press Q to stop all services." -ForegroundColor Cyan

    if ($TimeoutSec -gt 0) {
        # Smoke-test mode: idle until the deadline, then fall through to the
        # finally block which stops every service window.
        $deadline = (Get-Date).AddSeconds($TimeoutSec)
        while ((Get-Date) -lt $deadline) {
            Start-Sleep -Milliseconds 200
        }
    } else {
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
}
finally {
    Write-Host ""
    # Primary cleanup: kill each wrapper PID and, transitively, the whole
    # service process tree (uvicorn reloader / vite children included).
    foreach ($svc in $services) {
        if ($svc.Pid -gt 0) {
            & taskkill.exe /PID $svc.Pid /T /F *> $null
        }
        # Best effort by window title for any process that survived the tree.
        & taskkill.exe /F /T /FI "WINDOWTITLE eq $($svc.Title)" *> $null
    }
    foreach ($svc in $services) {
        Remove-Item -LiteralPath $svc.Script -Force -ErrorAction SilentlyContinue
    }
    if ($services.Count -gt 0) {
        Write-Host "[dev] service windows stopped" -ForegroundColor DarkGray
    }
}
