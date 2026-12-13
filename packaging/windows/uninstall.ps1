[CmdletBinding()]
param(
    [string]$InstallDir = "",
    [switch]$Quiet
)

$ErrorActionPreference = "Stop"
$AppName = "rsync-commander"
$ArpKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$AppName"

function Say([string]$msg) {
    if (-not $Quiet) {
        Write-Host "==> $msg" -ForegroundColor Cyan
    }
}

function Broadcast-EnvChange {
    try {
        Add-Type -Namespace Win32 -Name NativeMethods -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("user32.dll", SetLastError=true, CharSet=System.Runtime.InteropServices.CharSet.Auto)]
public static extern System.IntPtr SendMessageTimeout(
    System.IntPtr hWnd, uint Msg, System.UIntPtr wParam, string lParam,
    uint fuFlags, uint uTimeout, out System.UIntPtr lpdwResult);
'@ -ErrorAction SilentlyContinue | Out-Null
        $res = [System.UIntPtr]::Zero
        [Win32.NativeMethods]::SendMessageTimeout([IntPtr]0xffff, 0x001A, [UIntPtr]::Zero, "Environment", 2, 2000, [ref]$res) | Out-Null
    } catch {
    }
}

if (-not $InstallDir -and (Test-Path $ArpKey)) {
    $InstallDir = (Get-ItemProperty -Path $ArpKey -Name InstallLocation -ErrorAction SilentlyContinue).InstallLocation
}
if (-not $InstallDir) {
    $InstallDir = Split-Path -Parent $MyInvocation.MyCommand.Path
}
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir)

# Move cwd out of InstallDir so Windows can remove the folder after exit.
Set-Location $env:TEMP

$Running = Get-Process -Name $AppName -ErrorAction SilentlyContinue
if ($Running) {
    Say "stopping running $AppName instance(s)"
    $Running | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 500
}

$ProgramsLnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\$AppName.lnk"
if (Test-Path $ProgramsLnk) { Remove-Item $ProgramsLnk -Force -ErrorAction SilentlyContinue }
$DeskLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "$AppName.lnk"
if (Test-Path $DeskLnk) { Remove-Item $DeskLnk -Force -ErrorAction SilentlyContinue }

$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($UserPath) {
    $CleanTarget = $InstallDir.TrimEnd('\')
    $Kept = @($UserPath -split ';' | Where-Object { $_ -and ($_.TrimEnd('\') -ine $CleanTarget) })
    [Environment]::SetEnvironmentVariable("Path", ($Kept -join ';'), "User")
    Broadcast-EnvChange
}

if (Test-Path $ArpKey) {
    Remove-Item $ArpKey -Recurse -Force -ErrorAction SilentlyContinue
}

if (Test-Path $InstallDir) {
    Say "removing $InstallDir"
    foreach ($sub in @("_internal", "$AppName.exe")) {
        $p = Join-Path $InstallDir $sub
        if (Test-Path $p) {
            Remove-Item $p -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    Start-Process -FilePath "cmd.exe" -ArgumentList "/c timeout /t 1 /nobreak >nul & rmdir /s /q `"$InstallDir`"" -WindowStyle Hidden | Out-Null
}

Say "uninstalled $AppName"
