param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("start", "stop")]
    [string]$Action,

    [string]$DsxExe = ""
)

$ErrorActionPreference = "Stop"
$LogFile = Join-Path $PSScriptRoot "dsx_ctl.log"
$HidHideCli = "C:\Program Files\Nefarius Software Solutions\HidHide\x64\HidHideCLI.exe"

function Write-Log([string]$msg) {
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $LogFile -Value "$ts [$Action] $msg" -Encoding UTF8
}

function Find-DsxLauncher {
    if ($DsxExe -and (Test-Path $DsxExe)) { return $DsxExe }
    $steamPaths = @()
    foreach ($reg in @(
        @{ Path = "HKCU:\Software\Valve\Steam"; Name = "SteamPath" },
        @{ Path = "HKLM:\SOFTWARE\WOW6432Node\Valve\Steam"; Name = "InstallPath" },
        @{ Path = "HKLM:\SOFTWARE\Valve\Steam"; Name = "InstallPath" }
    )) {
        try {
            $v = (Get-ItemProperty -Path $reg.Path -Name $reg.Name -ErrorAction Stop).($reg.Name)
            if ($v -and (Test-Path $v) -and ($steamPaths -notcontains $v)) { $steamPaths += $v }
        } catch {}
    }
    $libs = @()
    foreach ($sp in $steamPaths) {
        $libs += $sp
        $vdf = Join-Path $sp "steamapps\libraryfolders.vdf"
        if (Test-Path $vdf) {
            $txt = Get-Content -Path $vdf -Raw -ErrorAction SilentlyContinue
            foreach ($m in [regex]::Matches($txt, '"path"\s+"([^"]+)"')) {
                $p = $m.Groups[1].Value -replace '\\\\', '\'
                if ((Test-Path $p) -and ($libs -notcontains $p)) { $libs += $p }
            }
        }
    }
    foreach ($lib in $libs) {
        $cand = Join-Path $lib "steamapps\common\DSX\DSX.exe"
        if (Test-Path $cand) { return $cand }
    }
    return $null
}

function Send-SoftCloseToDsx {
    $sig = @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public static class WinClose {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lParam);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);
    public static int ClosePids(HashSet<uint> pids) {
        int sent = 0;
        EnumWindows((h, l) => {
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            if (pids.Contains(pid)) {
                PostMessage(h, 0x0010, IntPtr.Zero, IntPtr.Zero); // WM_CLOSE
                sent++;
            }
            return true;
        }, IntPtr.Zero);
        return sent;
    }
}
'@
    if (-not ("WinClose" -as [type])) {
        Add-Type -TypeDefinition $sig -ErrorAction SilentlyContinue | Out-Null
    }
    $procs = Get-Process -Name "DSX" -ErrorAction SilentlyContinue
    if (-not $procs) { return 0 }
    $set = New-Object 'System.Collections.Generic.HashSet[uint32]'
    foreach ($p in $procs) { [void]$set.Add([uint32]$p.Id) }
    return [WinClose]::ClosePids($set)
}

if ($Action -eq "start") {
    $engine = Get-Process -Name "DSX.Engine.Tray.Windows" -ErrorAction SilentlyContinue
    if ($engine) {
        Write-Log "DSX already running (Engine PID=$($engine.Id))"
        exit 0
    }
    $launcher = Find-DsxLauncher
    if (-not $launcher) {
        Write-Log "DSX.exe not found in Steam libraries"
        exit 1
    }
    Write-Log "Starting $launcher"
    Start-Process -FilePath $launcher -WorkingDirectory (Split-Path $launcher -Parent)
    exit 0
}

if ($Action -eq "stop") {
    $any = Get-Process -Name "DSX","DSX.Engine.Tray.Windows","DSX.Steam" -ErrorAction SilentlyContinue
    if (-not $any) {
        Write-Log "DSX is not running"
        exit 0
    }

    # 1. Soft close via WM_CLOSE so DSX Engine shuts down cleanly and disables HidHide
    $sent = Send-SoftCloseToDsx
    Write-Log "Sent WM_CLOSE to $sent DSX window(s)"

    $deadline = (Get-Date).AddSeconds(6)
    while ((Get-Date) -lt $deadline) {
        if (-not (Get-Process -Name "DSX","DSX.Engine.Tray.Windows","DSX.Steam" -ErrorAction SilentlyContinue)) {
            break
        }
        Start-Sleep -Milliseconds 250
    }

    # 2. Fallback: force stop leftovers and ensure HidHide cloaking is turned off
    $left = Get-Process -Name "DSX","DSX.Engine.Tray.Windows","DSX.Steam" -ErrorAction SilentlyContinue
    if ($left) {
        Write-Log "Leftover processes ($($left.Name -join ', ')) — stopping and disabling HidHide"
        $left | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 400
        if (Test-Path $HidHideCli) {
            $p = Start-Process -FilePath $HidHideCli -ArgumentList "--cloak-off" -WindowStyle Hidden -PassThru
            if (-not $p.WaitForExit(3000)) {
                $p.Kill()
                Write-Log "HidHideCLI --cloak-off timed out"
            } else {
                Write-Log "HidHideCLI --cloak-off done (rc=$($p.ExitCode))"
            }
        }
    } else {
        Write-Log "DSX exited cleanly (HidHide disabled by engine)"
    }
    exit 0
}
