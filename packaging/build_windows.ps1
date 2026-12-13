# Build dist\rsync-commander-<ver>-windows-x64.zip,
#       dist\rsync-commander-<ver>-windows-x64-install.exe (Inno Setup 6), and
#       dist\rsync-commander-<ver>-windows-x64.msix (Windows SDK makeappx.exe).
#
#   $env:RC_VARIANT = "gui"   (default: GUI + CLI)
#   $env:RC_VARIANT = "cli"   (CLI only: tui, batch, copy; no Qt)
#   -RequireAll               fail if ISCC.exe or makeappx.exe is missing (auto-on in CI)
[CmdletBinding()]
param(
    [switch]$RequireAll,
    [string]$Version = "",
    [string]$Publisher = "CN=2bitoperations"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

if (-not $Version -and $env:BUILD_VERSION) {
    $Version = $env:BUILD_VERSION.Trim()
}
if (-not $Version) {
    $Version = (& uv run --no-project python -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])").Trim()
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if ($Version -notmatch '^(\d+)\.(\d+)\.(\d+)') {
    throw "BUILD_VERSION '$Version' must start with numeric X.Y.Z"
}
$Maj, $Min, $Pat = $Matches[1], $Matches[2], $Matches[3]
$NumericVersion = "$Maj.$Min.$Pat"
$MsixVersion = "$NumericVersion.0"

$Arch = ($env:PROCESSOR_ARCHITECTURE).ToLower()
if ($Arch -in @("amd64", "x86_64")) { $Arch = "x64" }
$Variant = if ($env:RC_VARIANT) { $env:RC_VARIANT } else { "gui" }
if ($Variant -eq "cli") {
    $Name = "rsync-commander-cli-$Version-windows-$Arch"
    $Groups = @("--group", "build", "--no-group", "gui")
} else {
    $Name = "rsync-commander-$Version-windows-$Arch"
    $Groups = @("--group", "build", "--group", "gui")
}

$StrictTools = $RequireAll -or ($env:GITHUB_ACTIONS -eq "true")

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

function Find-Tool([string]$CmdName, [string[]]$Candidates) {
    $cmd = Get-Command $CmdName -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($glob in $Candidates) {
        $hits = Get-Item $glob -ErrorAction SilentlyContinue | Sort-Object FullName -Descending
        if ($hits) { return $hits[0].FullName }
    }
    return $null
}

Write-Host "==> PyInstaller ($Version, $Arch, $Variant)"
Remove-Tree "build"
Remove-Tree "dist"
New-Item -ItemType Directory -Path "build" -Force | Out-Null

& uv run --no-project python -c @"
from pathlib import Path
t = '''VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=($Maj, $Min, $Pat, 0),
    prodvers=($Maj, $Min, $Pat, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName', '2bitoperations'),
        StringStruct('FileDescription', 'rsync-commander'),
        StringStruct('FileVersion', '$Version'),
        StringStruct('InternalName', 'rsync-commander'),
        StringStruct('OriginalFilename', 'rsync-commander.exe'),
        StringStruct('ProductName', 'rsync-commander'),
        StringStruct('ProductVersion', '$Version')
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)'''
Path('build/win_version.txt').write_text(t, encoding='utf-8')
"@
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($Variant -eq "cli") {
    & uv run --no-project python -c "from pathlib import Path; import sys; sys.path.insert(0, 'src'); from rcommander.install import _write_ico_fallback; _write_ico_fallback(Path('src/rcommander/assets/icon.png'), Path('build/icon.ico'))"
} else {
    $prevQpa = $env:QT_QPA_PLATFORM
    $env:QT_QPA_PLATFORM = "offscreen"
    try {
        & uv run --group gui python -c "import sys; from PySide6.QtGui import QGuiApplication; a=QGuiApplication(sys.argv); from rcommander.gui.icon import write_ico, write_msix_assets; write_ico('build/icon.ico'); write_msix_assets('build/msix_assets')"
    } finally {
        $env:QT_QPA_PLATFORM = $prevQpa
    }
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$prevBuildVer = $env:BUILD_VERSION
$env:BUILD_VERSION = $Version
try {
    & uv run @Groups pyinstaller --noconfirm --clean packaging/rsync-commander.spec
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    $env:BUILD_VERSION = $prevBuildVer
}

Write-Host "==> smoke test"
$Exe = Join-Path $Root "dist\rsync-commander\rsync-commander.exe"
$VerText = (& $Exe --version | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host $VerText
if ($VerText -notmatch [regex]::Escape($Version)) {
    throw "Expected --version to report '$Version', got '$VerText'"
}

$Tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("rc-smoke-" + [guid]::NewGuid().ToString("N"))
try {
    $SrcSub = Join-Path $Tmp "src\sub"
    $Dst = Join-Path $Tmp "dst"
    New-Item -ItemType Directory -Path $SrcSub, $Dst -Force | Out-Null
    $Bytes = New-Object byte[] 3000000
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($Bytes)
    $SrcFile = Join-Path $SrcSub "a.bin"
    [System.IO.File]::WriteAllBytes($SrcFile, $Bytes)

    & $Exe copy (Join-Path $Tmp "src") $Dst | Out-Null
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $DstFile = Join-Path $Dst "src\sub\a.bin"
    if (-not (Test-Path $DstFile)) { throw "Smoke test missing copied file: $DstFile" }
    $h1 = (Get-FileHash $SrcFile -Algorithm SHA256).Hash
    $h2 = (Get-FileHash $DstFile -Algorithm SHA256).Hash
    if ($h1 -ne $h2) { throw "Smoke test hash mismatch: $h1 != $h2" }
} finally {
    if (Test-Path $Tmp) { Remove-Item $Tmp -Recurse -Force -ErrorAction SilentlyContinue }
}

Write-Host "==> zip archive (with PowerShell install/uninstall)"
$ZipStage = Join-Path $Root "build\zip-stage"
Remove-Tree $ZipStage
New-Item -ItemType Directory -Path $ZipStage -Force | Out-Null
Copy-Item -Path (Join-Path $Root "dist\rsync-commander\*") -Destination $ZipStage -Recurse -Force
foreach ($script in @("install.cmd", "install.ps1", "uninstall.cmd", "uninstall.ps1")) {
    Copy-Item -Path (Join-Path $Root "packaging\windows\$script") -Destination (Join-Path $ZipStage $script) -Force
}
$ZipPath = Join-Path $Root "dist\$Name.zip"
Compress-Archive -Path (Join-Path $ZipStage "*") -DestinationPath $ZipPath -Force
Write-Host ("Built {0} ({1:N1} MiB)" -f $ZipPath, ((Get-Item $ZipPath).Length / 1MB))

$Iscc = Find-Tool "iscc" @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
)
if ($Iscc -and $Variant -ne "cli") {
    Write-Host "==> Inno Setup graphical installer"
    & $Iscc "/DAppVersion=$Version" "/DAppArch=$Arch" (Join-Path $Root "packaging\windows\installer.iss")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $InstallExe = Join-Path $Root "dist\$Name-install.exe"
    Write-Host ("Built {0} ({1:N1} MiB)" -f $InstallExe, ((Get-Item $InstallExe).Length / 1MB))
} elseif ($Variant -ne "cli") {
    if ($StrictTools) {
        throw "Inno Setup 6 (ISCC.exe) not found; cannot build -install.exe."
    }
    Write-Host "NOTE: Inno Setup (ISCC.exe) not found; skipping -install.exe (zip bundle ready)."
}

if ($Variant -ne "cli") {
    Write-Host "==> staging MSIX layout"
    $MsixStage = Join-Path $Root "build\msix"
    $MsixAssets = Join-Path $MsixStage "Assets"
    Remove-Tree $MsixStage
    New-Item -ItemType Directory -Path $MsixAssets -Force | Out-Null
    Copy-Item -Path (Join-Path $Root "dist\rsync-commander\*") -Destination $MsixStage -Recurse -Force
    Copy-Item -Path (Join-Path $Root "build\msix_assets\*") -Destination $MsixAssets -Force
    $ManifestTpl = Get-Content -Path (Join-Path $Root "packaging\windows\AppxManifest.xml.in") -Raw -Encoding UTF8
    $ManifestXml = $ManifestTpl.Replace("@PUBLISHER@", $Publisher).Replace("@MSIX_VERSION@", $MsixVersion)
    $ManifestPath = Join-Path $MsixStage "AppxManifest.xml"
    [System.IO.File]::WriteAllText($ManifestPath, $ManifestXml, [System.Text.UTF8Encoding]::new($false))
    [xml](Get-Content -Path $ManifestPath -Raw -Encoding UTF8) | Out-Null

    $MakeAppx = Find-Tool "makeappx" @(
        "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\makeappx.exe"
    )
    if ($MakeAppx) {
        Write-Host "==> packaging MSIX via makeappx.exe"
        $MsixPath = Join-Path $Root "dist\$Name.msix"
        & $MakeAppx pack /d $MsixStage /p $MsixPath /o
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        Write-Host ("Built {0} ({1:N1} MiB)" -f $MsixPath, ((Get-Item $MsixPath).Length / 1MB))
    } elseif ($StrictTools) {
        throw "Windows SDK makeappx.exe not found; cannot build .msix."
    } else {
        Write-Host "NOTE: Windows SDK makeappx.exe not found; staged build\msix\AppxManifest.xml (skipping .msix pack)."
    }
}
