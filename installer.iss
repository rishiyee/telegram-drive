; Per-user installer. Build with: iscc /DAppVersion=0.1.0 installer.iss
[Setup]
AppId={{7E1B6B0C-52B4-4B0E-9C53-6D3F0A6C2B11}
AppName=Telegram Drive
AppVersion={#AppVersion}
AppPublisher=rishiyee
AppPublisherURL=https://github.com/rishiyee/telegram-drive
DefaultDirName={localappdata}\Programs\TelegramDrive
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\TelegramDrive.exe
OutputDir=dist
OutputBaseFilename=TelegramDriveSetup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\TelegramDrive\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Telegram Drive"; Filename: "{app}\TelegramDrive.exe"
Name: "{autodesktop}\Telegram Drive"; Filename: "{app}\TelegramDrive.exe"; Tasks: desktopicon

[Registry]
; The app adds this only if the user ticks "Start with Windows"; remove it on uninstall.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "TelegramDrive"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\TelegramDrive.exe"; Description: "Open Telegram Drive"; Flags: nowait postinstall skipifsilent
