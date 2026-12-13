<#
.SYNOPSIS
Install standalone rsync-commander on Windows (per-user, no admin required by default).

.EXAMPLE
  .\install.cmd                  install to %LOCALAPPDATA%\Programs\rsync-commander
  .\install.cmd -DesktopShortcut also create a Desktop icon
  .\install.cmd -NoPath          skip adding install dir to user PATH
#>
[CmdletBinding()]
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\Programs\rsync-commander",
    [switch]$NoPath,
    [switch]$DesktopShortcut,
    [switch]$SkipVCRedist,
    [switch]$Quiet
)

$ErrorActionPreference = "Stop"
$AppName = "rsync-commander"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path

function Say([string]$msg) {
    if (-not $Quiet) {
        Write-Host "==> $msg" -ForegroundColor Cyan
    }
}

function Remove-Tree([string]$Path) {
    if (-not (Test-Path $Path)) { return }
    Remove-Item $Path -Recurse -Force -ErrorAction SilentlyContinue
    if (Test-Path $Path) {
        Start-Sleep -Milliseconds 300
        cmd /c rmdir /s /q "`"$Path`"" 2>$null
    }
    if (Test-Path $Path) {
        Remove-Item $Path -Recurse -Force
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

# Locate standalone payload alongside install.ps1 (or under app\).
if (Test-Path (Join-Path $Here "$AppName.exe")) {
    $Payload = $Here
} elseif (Test-Path (Join-Path $Here "app\$AppName.exe")) {
    $Payload = Join-Path $Here "app"
} else {
    throw "Could not find $AppName.exe next to $Here. Run this from an extracted release archive or use the checkout install.cmd."
}

Say "clearing Zone.Identifier marks if downloaded"
Get-ChildItem -Path $Here -Recurse -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue

$Running = Get-Process -Name $AppName -ErrorAction SilentlyContinue
if ($Running) {
    Say "stopping running $AppName instance(s)"
    $Running | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 500
}

if (-not $SkipVCRedist) {
    $vcKey = "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64"
    $vcOk = (Test-Path $vcKey) -and ((Get-ItemProperty -Path $vcKey -Name Installed -ErrorAction SilentlyContinue).Installed -eq 1)
    if (-not $vcOk) {
        Say "installing Microsoft Visual C++ 2015-2022 Redistributable (x64)"
        $vcExe = Join-Path $env:TEMP "vc_redist.x64.exe"
        Invoke-WebRequest -UseBasicParsing -Uri "https://aka.ms/vs/17/release/vc_redist.x64.exe" -OutFile $vcExe
        Start-Process -FilePath $vcExe -ArgumentList "/install", "/passive", "/norestart" -Wait -Verb RunAs
    }
}

$InstallDir = [System.IO.Path]::GetFullPath($InstallDir)
Say "installing $AppName to $InstallDir"
if (Test-Path $InstallDir) {
    foreach ($sub in @("_internal", "$AppName.exe", "uninstall.ps1", "uninstall.cmd")) {
        $target = Join-Path $InstallDir $sub
        if (Test-Path $target) {
            if ((Get-Item $target) -is [System.IO.DirectoryInfo]) {
                Remove-Tree $target
            } else {
                Remove-Item $target -Force
            }
        }
    }
} else {
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
}

Copy-Item -Path (Join-Path $Payload "$AppName.exe") -Destination (Join-Path $InstallDir "$AppName.exe") -Force
if (Test-Path (Join-Path $Payload "_internal")) {
    Copy-Item -Path (Join-Path $Payload "_internal") -Destination (Join-Path $InstallDir "_internal") -Recurse -Force
}
Copy-Item -Path (Join-Path $Here "uninstall.ps1") -Destination (Join-Path $InstallDir "uninstall.ps1") -Force
Copy-Item -Path (Join-Path $Here "uninstall.cmd") -Destination (Join-Path $InstallDir "uninstall.cmd") -Force

$ExePath = Join-Path $InstallDir "$AppName.exe"
$VersionOut = ""
try {
    $VersionOut = (& $ExePath --version 2>$null | Out-String).Trim()
} catch {
}
$AppVersion = if ($VersionOut -match '(\d+\.\d+\.\d+)') { $Matches[1] } else { "0.2.0" }

Say "creating Start Menu shortcut"
$ProgramsDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
New-Item -ItemType Directory -Path $ProgramsDir -Force | Out-Null
$WshShell = New-Object -ComObject WScript.Shell
$Lnk = $WshShell.CreateShortcut((Join-Path $ProgramsDir "$AppName.lnk"))
$Lnk.TargetPath = $ExePath
$Lnk.IconLocation = "$ExePath,0"
$Lnk.Description = "Dual-panel file commander that syncs big files over ssh"
$Lnk.Save()

if ($DesktopShortcut) {
    $DeskDir = [Environment]::GetFolderPath("Desktop")
    $DLnk = $WshShell.CreateShortcut((Join-Path $DeskDir "$AppName.lnk"))
    $DLnk.TargetPath = $ExePath
    $DLnk.IconLocation = "$ExePath,0"
    $DLnk.Save()
}

if (-not $NoPath) {
    $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $Entries = @()
    if ($UserPath) { $Entries = @($UserPath -split ';' | Where-Object { $_ }) }
    if (-not ($Entries | Where-Object { $_.TrimEnd('\') -ieq $InstallDir.TrimEnd('\') })) {
        Say "adding $InstallDir to user PATH"
        $NewPath = ($Entries + $InstallDir) -join ';'
        [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
        Broadcast-EnvChange
    }
}

# Remove any Inno Setup ARP entry for the same app so Installed Apps has a single item.
$InnoArp = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{8D6E4A21-2B7F-4D5A-9F3D-48B5B87B3A90}_is1"
if (Test-Path $InnoArp) { Remove-Item $InnoArp -Recurse -Force -ErrorAction SilentlyContinue }

$ArpKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$AppName"
New-Item -Path $ArpKey -Force | Out-Null
$UninstallPs1 = Join-Path $InstallDir "uninstall.ps1"
Set-ItemProperty -Path $ArpKey -Name "DisplayName" -Value $AppName
Set-ItemProperty -Path $ArpKey -Name "DisplayVersion" -Value $AppVersion
Set-ItemProperty -Path $ArpKey -Name "Publisher" -Value "2bitoperations"
Set-ItemProperty -Path $ArpKey -Name "URLInfoAbout" -Value "https://github.com/2bitoperations/rsync-commander"
Set-ItemProperty -Path $ArpKey -Name "InstallLocation" -Value $InstallDir
Set-ItemProperty -Path $ArpKey -Name "DisplayIcon" -Value $ExePath
Set-ItemProperty -Path $ArpKey -Name "UninstallString" -Value "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$UninstallPs1`""
Set-ItemProperty -Path $ArpKey -Name "QuietUninstallString" -Value "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$UninstallPs1`" -Quiet"
New-ItemProperty -Path $ArpKey -Name "NoModify" -Value 1 -PropertyType DWord -Force | Out-Null
New-ItemProperty -Path $ArpKey -Name "NoRepair" -Value 1 -PropertyType DWord -Force | Out-Null

if (-not (Get-Command ssh -ErrorAction SilentlyContinue)) {
    Write-Host "NOTE: OpenSSH 'ssh.exe' was not found on PATH. Local sync works; enable Windows OpenSSH Client for remote hosts." -ForegroundColor Yellow
}

Say "done ($AppName $AppVersion installed to $InstallDir)"
