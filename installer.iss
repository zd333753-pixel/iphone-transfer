#ifndef AppExe
  #define AppExe "release\iPhoneTransferNext.exe"
#endif

[Setup]
AppId={{C9B8BC04-558E-4795-A24C-99BAA26F94D7}
AppName=iPhone Transfer
AppVersion=1.2.0
AppVerName=iPhone Transfer 1.2
AppPublisher=iPhone Transfer
DefaultDirName={localappdata}\Programs\iPhone Transfer
DefaultGroupName=iPhone Transfer
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=release
OutputBaseFilename=iPhoneTransfer-Setup
SetupIconFile=assets\app.ico
UninstallDisplayIcon={app}\iPhoneTransfer.exe
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
SetupLogging=no

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Ярлыки:"

[Files]
Source: "{#AppExe}"; DestDir: "{app}"; DestName: "iPhoneTransfer.exe"; Flags: ignoreversion
Source: "SOURCE-README.md"; DestDir: "{app}"; DestName: "Инструкция.md"; Flags: ignoreversion

[Icons]
Name: "{group}\iPhone Transfer"; Filename: "{app}\iPhoneTransfer.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\iPhone Transfer"; Filename: "{app}\iPhoneTransfer.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\iPhoneTransfer.exe"; Description: "Запустить iPhone Transfer"; Flags: nowait postinstall skipifsilent

; No personal configuration, archive, device ID or key is installed.
; Uninstall removes program files and shortcuts only; media are never deleted.
