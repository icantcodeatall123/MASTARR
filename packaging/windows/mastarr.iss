; Mastarr's installer (Inno Setup 6). Installs for the person who runs it, without administrator rights.
; An update is this same installer run by Mastarr itself with /VERYSILENT /UPDATE=1 /TRAY=0|1: it waits for Mastarr to
; close, replaces its files and opens it again. The library and settings live in %LOCALAPPDATA%\Mastarr, never touched
; by an install or an update.

#ifndef Version
  #define Version "0.0.0.0"
#endif

[Setup]
AppId={{6E2B7D1C-3C55-4F0B-9B1E-5F0B7E6A4D21}
AppName=Mastarr
AppVersion={#Version}
AppVerName=Mastarr
AppPublisher=Mastarr
VersionInfoVersion={#Version}
DefaultDirName={autopf}\Mastarr
DisableProgramGroupPage=yes
DisableDirPage=no
DisableWelcomePage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
LicenseFile={#App}\LICENSE.txt
SetupIconFile={#App}\..\..\..\desktop\mastarr.ico
UninstallDisplayIcon={app}\Mastarr.exe
UninstallDisplayName=Mastarr
WizardStyle=modern dynamic
OutputBaseFilename=Mastarr-Setup-{#Version}
Compression=lzma2/max
SolidCompression=yes
CloseApplications=no
SetupLogging=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "autostart"; Description: "Start Mastarr with Windows, in the tray (recommended: it looks for downloads while it runs)"
Name: "desktopicon"; Description: "Put an icon on the desktop"; Flags: unchecked

[InstallDelete]
; the previous version's code, so nothing of it is left to load
Type: filesandordirs; Name: "{app}\server"

[Files]
Source: "{#App}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Work}\MicrosoftEdgeWebview2Setup.exe"; Flags: dontcopy

[Icons]
Name: "{autoprograms}\Mastarr"; Filename: "{app}\Mastarr.exe"; AppUserModelID: "Mastarr.Desktop"
Name: "{autodesktop}\Mastarr"; Filename: "{app}\Mastarr.exe"; AppUserModelID: "Mastarr.Desktop"; Tasks: desktopicon

[Registry]
; not on an update: it can have been switched off since, in the tray icon's menu
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Mastarr"; ValueData: """{app}\Mastarr.exe"" --tray"; Tasks: autostart; Check: not IsUpdate

[Run]
Filename: "{app}\Mastarr.exe"; Description: "Open Mastarr"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\server"

[Code]
const
  Running = 'Local\MastarrDesktop';
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  WebView2 = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function IsUpdate: Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

function WaitForExit(Seconds: Integer): Boolean;
var
  I: Integer;
begin
  for I := 1 to Seconds * 5 do
  begin
    if not CheckForMutexes(Running) then
      Break;
    Sleep(200);
  end;
  Result := not CheckForMutexes(Running);
end;

{ Ask a running Mastarr to close and wait until it has. }
function CloseMastarr(Exe: String): Boolean;
var
  Code: Integer;
begin
  if IsUpdate then
    WaitForExit(40);  { it is closing already }
  if CheckForMutexes(Running) and FileExists(Exe) then
    Exec(Exe, '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := WaitForExit(5);
end;

function HasWebView2: Boolean;
var
  Found: String;
begin
  Result := (RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\' + WebView2, 'pv', Found)
    or RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\' + WebView2, 'pv', Found))
    and (Found <> '') and (Found <> '0.0.0.0');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if not CloseMastarr(ExpandConstant('{app}\Mastarr.exe')) then
  begin
    Result := 'Mastarr is still running. Quit it from its icon next to the clock, then try again.';
    Exit;
  end;
  if not HasWebView2 then
  begin
    { Mastarr's window is drawn by Microsoft Edge WebView2, which Windows 11 has and some Windows 10 PCs lack }
    ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
    Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, Code);
  end;
end;

{ An update opens Mastarr again however it went: after a failed one, the version that was there. }
procedure DeinitializeSetup;
var
  Code: Integer;
  Exe, Args: String;
begin
  if not IsUpdate then
    Exit;
  try
    Exe := ExpandConstant('{app}\Mastarr.exe');
  except
    Exit;
  end;
  if ExpandConstant('{param:TRAY|0}') = '1' then
    Args := '--tray';
  if FileExists(Exe) then
    Exec(Exe, Args, '', SW_SHOWNORMAL, ewNoWait, Code);
end;

function InitializeUninstall: Boolean;
begin
  Result := CloseMastarr(ExpandConstant('{app}\Mastarr.exe'));
  if not Result then
    SuppressibleMsgBox('Mastarr is still running. Quit it from its icon next to the clock, then try again.', mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Data: String;
begin
  if Step <> usPostUninstall then
    Exit;
  RegDeleteValue(HKCU, RunKey, 'Mastarr');
  Data := ExpandConstant('{localappdata}\Mastarr');
  DelTree(Data + '\window', True, True, True);
  if DirExists(Data + '\data') and (SuppressibleMsgBox('Delete Mastarr''s own data too: its library list, settings, users, history and backups?' + #13#10#13#10 +
    'Your movies and shows stay where they are either way. Choose No to keep it for the next time you install Mastarr.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES) then
    DelTree(Data, True, True, True);
end;
