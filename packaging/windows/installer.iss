; Inno Setup 6 script for rsync-commander (per-user install, no admin required).
; Invoked by packaging/build_windows.ps1 with /DAppVersion=... /DAppArch=...

#ifndef AppVersion
  #define AppVersion "0.2.0"
#endif
#ifndef AppArch
  #define AppArch "x64"
#endif

[Setup]
AppId={{8D6E4A21-2B7F-4D5A-9F3D-48B5B87B3A90}
AppName=rsync-commander
AppVersion={#AppVersion}
AppPublisher=2bitoperations
AppPublisherURL=https://github.com/2bitoperations/rsync-commander
DefaultDirName={localappdata}\Programs\rsync-commander
DefaultGroupName=rsync-commander
PrivilegesRequired=lowest
ChangesEnvironment=yes
CloseApplications=yes
AppMutex=rsync-commander-app
OutputDir=..\..\dist
OutputBaseFilename=rsync-commander-{#AppVersion}-windows-{#AppArch}-install
SetupIconFile=..\..\build\icon.ico
UninstallDisplayIcon={app}\rsync-commander.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; Flags: unchecked
Name: "addtopath"; Description: "Add rsync-commander to user &PATH"

[Files]
Source: "..\..\dist\rsync-commander\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\rsync-commander"; Filename: "{app}\rsync-commander.exe"
Name: "{group}\Uninstall rsync-commander"; Filename: "{uninstallexe}"
Name: "{userdesktop}\rsync-commander"; Filename: "{app}\rsync-commander.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Tasks: addtopath; Check: NeedsAddPath(ExpandConstant('{app}'))

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""$u='https://aka.ms/vs/17/release/vc_redist.x64.exe'; $p=Join-Path $env:TEMP 'vc_redist.x64.exe'; Invoke-WebRequest -UseBasicParsing -Uri $u -OutFile $p; Start-Process -FilePath $p -ArgumentList '/install','/passive','/norestart' -Wait -Verb RunAs"""; StatusMsg: "Installing Microsoft Visual C++ Redistributable..."; Flags: runhidden waituntilterminated skipifdoesntexist; Check: NeedsVCRedist
Filename: "{app}\rsync-commander.exe"; Description: "Launch rsync-commander"; Flags: nowait postinstall skipifsilent

[Code]
function NeedsVCRedist(): Boolean;
var
  Installed: Cardinal;
begin
  Result := True;
  if RegQueryDWordValue(HKEY_LOCAL_MACHINE, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed) then
  begin
    if Installed = 1 then
      Result := False;
  end;
end;

function NeedsAddPath(Param: string): boolean;
var
  OrigPath: string;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', OrigPath) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Uppercase(Param) + ';', ';' + Uppercase(OrigPath) + ';') = 0;
end;

procedure RemoveFromUserPath(Param: string);
var
  OrigPath, NewPath, Seg, Target: string;
  P: Integer;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', OrigPath) then
    exit;
  Target := Uppercase(RemoveBackslashUnlessRoot(Trim(Param)));
  NewPath := '';
  while OrigPath <> '' do
  begin
    P := Pos(';', OrigPath);
    if P = 0 then
    begin
      Seg := OrigPath;
      OrigPath := '';
    end
    else
    begin
      Seg := Copy(OrigPath, 1, P - 1);
      Delete(OrigPath, 1, P);
    end;
    if (Trim(Seg) <> '') and (Uppercase(RemoveBackslashUnlessRoot(Trim(Seg))) <> Target) then
    begin
      if NewPath <> '' then
        NewPath := NewPath + ';';
      NewPath := NewPath + Seg;
    end;
  end;
  RegWriteExpandStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', NewPath);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    // Remove ARP entry written by PowerShell/checkout installer so Installed Apps stays deduped.
    RegDeleteKeyIncludingSubkeys(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\rsync-commander');
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    RemoveFromUserPath(ExpandConstant('{app}'));
  end;
end;
