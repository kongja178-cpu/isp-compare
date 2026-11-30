; Inno Setup script: per-user installer (no admin needed).
; Build: python build.py   then   ISCC installer\isp-compare.iss
; Expects dist\ISP Compare.exe (standard build). Output: dist\ISP.Compare.Setup.exe
#define AppName "ISP Compare"
#define AppVersion "0.2.1"

[Setup]
AppId={{6F1B7C52-3E0A-4C57-9B1D-5A2D8E4C7A10}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=ISP Compare
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=ISP.Compare.Setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\ISP Compare.exe
DisableProgramGroupPage=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "..\dist\ISP Compare.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\ISP Compare.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\ISP Compare.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ISP Compare.exe"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

; Results live in %LOCALAPPDATA%\ISP Compare and are intentionally kept on uninstall.
