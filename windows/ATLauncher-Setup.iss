; Inno Setup Script to package standalone ATLauncher-Setup-v0.1.0-alpha-Windows-x64.exe
; Prerequisites: Run `build_exe.bat` first so `dist\ATLauncher\ATLauncher.exe` exists.

#define MyAppName "AT Launcher"
#define MyAppVersion "0.1.0-alpha"
#define MyAppPublisher "AT Launcher Contributors"
#define MyAppExeName "ATLauncher.exe"

[Setup]
AppId={{8E93E2F4-52A4-48D8-9E15-21B70F89A1A0}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
OutputDir=..\installers
OutputBaseFilename=ATLauncher-Setup-v{#MyAppVersion}-Windows-x64
SetupIconFile=assets\at_launcher.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"
Name: "german"; MessagesFile: "compiler:Languages\German.isl"
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\ATLauncher\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\ATLauncher\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName} (Alpha)"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Classes\ror2mm"; ValueType: string; ValueName: ""; ValueData: "URL:AT Launcher Thunderstore Protocol"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\ror2mm"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\ror2mm\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"",0"
Root: HKA; Subkey: "Software\Classes\ror2mm\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
