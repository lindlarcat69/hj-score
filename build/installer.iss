#ifndef AppVer
  #define AppVer "0.0.0"
#endif
[Setup]
AppId={{7C1E2B54-9A0B-4E1D-9F5B-3D51C0A0E7A1}
AppName=HJ扒譜
AppVersion={#AppVer}
AppPublisher=黃杰
DefaultDirName={localappdata}\Programs\HJScore
DefaultGroupName=HJ扒譜
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=HJScore-Setup
Compression=lzma2/max
LZMAUseSeparateProcess=yes
SolidCompression=yes
LZMANumBlockThreads=2
WizardStyle=modern
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\HJScore.exe
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "建立桌面捷徑"

[Files]
Source: "..\dist\HJScore\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\HJ扒譜"; Filename: "{app}\HJScore.exe"
Name: "{userdesktop}\HJ扒譜"; Filename: "{app}\HJScore.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\HJScore.exe"; Description: "開啟 HJ扒譜"; Flags: nowait postinstall; Check: ShouldLaunch

[Code]
function ShouldLaunch: Boolean;
begin
  { 自己點安裝檔：照常問要不要打開；自動更新：「現在更新」才重開，關程式時更新就不打開 }
  Result := (not WizardSilent) or (ExpandConstant('{param:relaunch|0}') = '1');
end;
