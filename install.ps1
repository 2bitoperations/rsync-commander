<#
.SYNOPSIS
Install rsync-commander from this checkout on Windows:
  - `rsync-commander` on your PATH (an editable uv tool install, so it tracks this checkout)
  - a Start Menu shortcut with icon (%APPDATA%\Microsoft\Windows\Start Menu\Programs)

.EXAMPLE
  .\install.cmd              install / reinstall (bypasses PowerShell script-signing policy)
  .\install.cmd -NoGui       CLI only (no Qt, no Start Menu shortcut)
  .\install.cmd -Uninstall   remove all of the above
  powershell -ExecutionPolicy Bypass -File .\install.ps1
#>
[CmdletBinding()]
param(
    [switch]$NoGui,
    [switch]$Uninstall,
    [switch]$Help
)

$ErrorActionPreference = "Stop"
$Name = "rsync-commander"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($Help) {
    Get-Help $MyInvocation.MyCommand.Path -Detailed
    exit 0
}

function Say([string]$msg) {
    Write-Host "==> $msg" -ForegroundColor Cyan
}

$StartMenuLnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\$Name.lnk"
$IconDir = Join-Path $env:LOCALAPPDATA $Name
$IconFile = Join-Path $IconDir "$Name.ico"
$ArpKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$Name"
$InnoArpKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{8D6E4A21-2B7F-4D5A-9F3D-48B5B87B3A90}_is1"

function Stop-RunningApp {
    $procs = Get-Process -Name $Name -ErrorAction SilentlyContinue
    if ($procs) {
        Say "stopping running $Name instance(s)"
        $procs | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500
    }
}

if ($Uninstall) {
    Stop-RunningApp
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try { & uv tool uninstall $Name 2>&1 | Out-Null } finally { $ErrorActionPreference = $prevEap }
    }
    if (Test-Path $StartMenuLnk) { Remove-Item $StartMenuLnk -Force }
    if (Test-Path $IconFile) { Remove-Item $IconFile -Force }
    if ((Test-Path $IconDir) -and -not (Get-ChildItem $IconDir -Force)) {
        Remove-Item $IconDir -Force
    }
    if (Test-Path $ArpKey) { Remove-Item $ArpKey -Recurse -Force -ErrorAction SilentlyContinue }
    Say "uninstalled $Name"
    exit 0
}

Unblock-File -Path $MyInvocation.MyCommand.Path -ErrorAction SilentlyContinue
Stop-RunningApp

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    foreach ($d in @("$env:USERPROFILE\.local\bin", "$env:USERPROFILE\.cargo\bin")) {
        if (Test-Path (Join-Path $d "uv.exe")) {
            $env:PATH = "$d;$env:PATH"
            break
        }
    }
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    $ans = Read-Host "uv is not installed. Install it now from astral.sh? [Y/n]"
    if ([string]::IsNullOrWhiteSpace($ans) -or $ans -match '^[Yy]') {
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
        $env:PATH = "$env:USERPROFILE\.local\bin;$env:PATH"
    } else {
        Write-Error "uv is required: https://docs.astral.sh/uv/"
        exit 1
    }
}

$Spec = if ($NoGui) { $Here } else { "${Here}[gui]" }
Say "installing $Name onto your PATH (uv tool install --editable)"
& uv tool install --force --editable $Spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$BinDir = (& uv tool dir --bin).Trim()
$PathNote = $false
$UserPath = [Environment]::GetEnvironmentVariable("PATH", "User")
if (-not ($UserPath -split ';' | Where-Object { $_ -and ($_.TrimEnd('\') -ieq $BinDir.TrimEnd('\')) })) {
    Say "adding $BinDir to your PATH"
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & uv tool update-shell 2>&1 | Out-Null } finally { $ErrorActionPreference = $prevEap }
    $env:PATH = "$BinDir;$env:PATH"
    $PathNote = $true
} elseif (-not ($env:PATH -split ';' | Where-Object { $_ -and ($_.TrimEnd('\') -ieq $BinDir.TrimEnd('\')) })) {
    $env:PATH = "$BinDir;$env:PATH"
}

$ExePath = Join-Path $BinDir "$Name.exe"
if (-not $NoGui) {
    Say "installing Start Menu launcher and icon"
    $prevQpa = $env:QT_QPA_PLATFORM
    $env:QT_QPA_PLATFORM = "offscreen"
    try {
        & $ExePath install-app
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } finally {
        $env:QT_QPA_PLATFORM = $prevQpa
    }
}

$VerOut = (& $ExePath --version 2>$null | Out-String).Trim()
$AppVer = if ($VerOut -match '(\d+\.\d+\.\d+)') { $Matches[1] } else { "0.2.0" }
if (Test-Path $InnoArpKey) { Remove-Item $InnoArpKey -Recurse -Force -ErrorAction SilentlyContinue }
New-Item -Path $ArpKey -Force | Out-Null
Set-ItemProperty -Path $ArpKey -Name "DisplayName" -Value $Name
Set-ItemProperty -Path $ArpKey -Name "DisplayVersion" -Value $AppVer
Set-ItemProperty -Path $ArpKey -Name "Publisher" -Value "2bitoperations"
Set-ItemProperty -Path $ArpKey -Name "URLInfoAbout" -Value "https://github.com/2bitoperations/rsync-commander"
Set-ItemProperty -Path $ArpKey -Name "InstallLocation" -Value $Here
if (Test-Path $IconFile) {
    Set-ItemProperty -Path $ArpKey -Name "DisplayIcon" -Value $IconFile
} else {
    Set-ItemProperty -Path $ArpKey -Name "DisplayIcon" -Value $ExePath
}
Set-ItemProperty -Path $ArpKey -Name "UninstallString" -Value "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$($MyInvocation.MyCommand.Path)`" -Uninstall"
Set-ItemProperty -Path $ArpKey -Name "QuietUninstallString" -Value "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$($MyInvocation.MyCommand.Path)`" -Uninstall"
New-ItemProperty -Path $ArpKey -Name "NoModify" -Value 1 -PropertyType DWord -Force | Out-Null
New-ItemProperty -Path $ArpKey -Name "NoRepair" -Value 1 -PropertyType DWord -Force | Out-Null

Say "done"
Write-Host "  run:       $Name            (GUI)    |  $Name --help"
if (-not $NoGui) {
    Write-Host "  launcher:  '$Name' in your Start Menu"
}
if ($PathNote) {
    Write-Host "  open a new terminal to pick up the PATH change"
}
Write-Host "  uninstall: `"$Here\install.cmd`" -Uninstall"
