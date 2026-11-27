# One-time setup for UAC-free elevated DSX auto-start/stop via Windows Task Scheduler.
# Creates DSX_Elevated_Start and DSX_Elevated_Stop with RunLevel=Highest and grants
# the current user Read & Execute (GRGX) permission so non-elevated Steam/launch.py can trigger them.
# Optionally enables start_in_background in DSX v3 settings.

param(
    [switch]$KeepWindowVisible,
    [string]$DsxExe = ""
)

$ErrorActionPreference = "Stop"

# Self-elevate once for Task Scheduler registration
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Requesting administrator privileges (one-time Task Scheduler setup)..." -ForegroundColor Cyan
    $argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"")
    if ($KeepWindowVisible) { $argList += "-KeepWindowVisible" }
    if ($DsxExe) { $argList += @("-DsxExe", "`"$DsxExe`"") }
    Start-Process powershell.exe -Verb RunAs -ArgumentList $argList -Wait
    exit 0
}

$UserName = "$env:USERDOMAIN\$env:USERNAME"
$UserSid  = ([System.Security.Principal.WindowsIdentity]::GetCurrent()).User.Value
$CtlPath  = Join-Path $PSScriptRoot "dsx_ctl.ps1"

if (-not (Test-Path $CtlPath)) {
    Write-Error "Missing $CtlPath"
    exit 1
}

$Sddl = "D:(A;;FA;;;BA)(A;;FA;;;SY)(A;;GRGX;;;$UserSid)"
$svc = New-Object -ComObject "Schedule.Service"
$svc.Connect()
$root = $svc.GetFolder("\")

function Register-DsxTask([string]$TaskName, [string]$ActionArg, [string]$Description) {
    $td = $svc.NewTask(0)
    $td.RegistrationInfo.Description = $Description
    $td.RegistrationInfo.Author = $UserName

    $td.Principal.UserId = $UserName
    $td.Principal.LogonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN
    $td.Principal.RunLevel  = 1  # TASK_RUNLEVEL_HIGHEST

    $td.Settings.Enabled = $true
    $td.Settings.AllowDemandStart = $true
    $td.Settings.DisallowStartIfOnBatteries = $false
    $td.Settings.StopIfGoingOnBatteries = $false
    $td.Settings.ExecutionTimeLimit = "PT0S"
    $td.Settings.MultipleInstances = 2  # TASK_INSTANCES_IGNORE_NEW

    $act = $td.Actions.Create(0)
    $act.Path = "powershell.exe"
    $extra = if ($DsxExe) { " -DsxExe `"$DsxExe`"" } else { "" }
    $act.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$CtlPath`" -Action $ActionArg$extra"
    $act.WorkingDirectory = $PSScriptRoot

    $null = $root.RegisterTaskDefinition($TaskName, $td, 6, $UserName, $null, 3, $Sddl)
    Write-Host "[OK] Task '$TaskName' registered (RunLevel=Highest, allowed for $UserName)" -ForegroundColor Green
}

Register-DsxTask -TaskName "DSX_Elevated_Start" -ActionArg "start" -Description "Silently start elevated DSX for DualSense speaker/haptics games"
Register-DsxTask -TaskName "DSX_Elevated_Stop"  -ActionArg "stop"  -Description "Softly close DSX and disable HidHide after game exit"

# Auto-locate DSX settings file to enable start_in_background (close DSX first so it won't overwrite)
if (-not $KeepWindowVisible) {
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
    $cfgCandidates = @()
    if ($DsxExe -and (Test-Path $DsxExe)) {
        $cfgCandidates += Join-Path (Split-Path $DsxExe -Parent) "Main_v3_Beta\DSX_Savefile\app_settings.v3.json"
    }
    $libs = @($steamPaths)
    foreach ($sp in $steamPaths) {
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
        $cfgCandidates += Join-Path $lib "steamapps\common\DSX\Main_v3_Beta\DSX_Savefile\app_settings.v3.json"
    }
    foreach ($cfg in $cfgCandidates) {
        if (Test-Path $cfg) {
            try {
                $raw = Get-Content -Path $cfg -Raw -Encoding UTF8
                if ($raw -match '"start_in_background"\s*:\s*false') {
                    $newRaw = $raw -replace '"start_in_background"\s*:\s*false', '"start_in_background": true'
                    [System.IO.File]::WriteAllText($cfg, $newRaw, (New-Object System.Text.UTF8Encoding($false)))
                    Write-Host "[OK] Enabled start_in_background in DSX settings" -ForegroundColor Green
                }
            } catch {
                Write-Warning "Could not update DSX settings: $_"
            }
            break
        }
    }
}

Write-Host ""
Write-Host "Done! Steam/launch.py can now start and stop DSX silently without UAC." -ForegroundColor Cyan
Start-Sleep -Seconds 3
