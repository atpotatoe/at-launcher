; Inno Setup 6 Script — Native Windows Setup Wizard for AT Launcher
; Automatically detects and installs missing Windows prerequisites (Edge WebView2 Runtime,
; Visual C++ 2015-2022 x64 Runtime, and .NET Framework 4.8) during installation.

#define MyAppName "AT Launcher"
#define MyAppVersion "0.1.2-alpha"
#define MyAppPublisher "AT Launcher Contributors"
#define MyAppURL "https://github.com/atpotatoe/at-launcher"
#define MyAppExeName "ATLauncher.exe"

[Setup]
AppId={{8E93E2F4-52A4-48D8-9E15-21B70F89A1A0}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
CloseApplications=yes
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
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
; Unchecked: taking nxm:// over from Vortex / Mod Organizer must be the user's choice
Name: "nxmhandler"; Description: "Open Nexus Mods links (nxm://, ""Mod Manager Download"") with AT Launcher"; GroupDescription: "Nexus Mods:"; Flags: unchecked

[Files]
Source: "dist\ATLauncher\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\ATLauncher\ATLauncher.exe.config"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\ATLauncher\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Classes\ror2mm"; ValueType: string; ValueName: ""; ValueData: "URL:AT Launcher Thunderstore Protocol"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\ror2mm"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\ror2mm\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"",0"
Root: HKA; Subkey: "Software\Classes\ror2mm\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""
Root: HKA; Subkey: "Software\Classes\nxm"; ValueType: string; ValueName: ""; ValueData: "URL:Nexus Mods (AT Launcher)"; Flags: uninsdeletekey; Tasks: nxmhandler
Root: HKA; Subkey: "Software\Classes\nxm"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""; Tasks: nxmhandler
Root: HKA; Subkey: "Software\Classes\nxm\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"",0"; Tasks: nxmhandler
Root: HKA; Subkey: "Software\Classes\nxm\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""; Tasks: nxmhandler

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
var
  DownloadPage: TDownloadWizardPage;
  NeedWebView2: Boolean;
  NeedVCRedist: Boolean;
  NeedDotNet48: Boolean;

function IsWebView2Installed(): Boolean;
var
  Version: String;
begin
  Result := False;
  if RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) then
    if (Version <> '') and (Version <> '0.0.0.0') then
    begin
      Result := True;
      Exit;
    end;

  if RegQueryStringValue(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) then
    if (Version <> '') and (Version <> '0.0.0.0') then
    begin
      Result := True;
      Exit;
    end;

  if RegQueryStringValue(HKCU, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) then
    if (Version <> '') and (Version <> '0.0.0.0') then
    begin
      Result := True;
      Exit;
    end;
end;

function IsVCRedistX64Installed(): Boolean;
var
  Installed: Cardinal;
begin
  Result := False;
  if RegQueryDWordValue(HKLM, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed) then
    if Installed = 1 then
    begin
      Result := True;
      Exit;
    end;

  if RegQueryDWordValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed) then
    if Installed = 1 then
    begin
      Result := True;
      Exit;
    end;

  if FileExists(ExpandConstant('{sys}\vcruntime140_1.dll')) then
    Result := True;
end;

function IsDotNet472OrNewerInstalled(): Boolean;
var
  Release: Cardinal;
begin
  Result := False;
  if RegQueryDWordValue(HKLM, 'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full', 'Release', Release) then
    if Release >= 461808 then
      Result := True;
end;

procedure RefreshPrerequisiteState();
begin
  NeedWebView2 := not IsWebView2Installed();
  NeedVCRedist := IsAdminInstallMode and (not IsVCRedistX64Installed());
  NeedDotNet48 := IsAdminInstallMode and (not IsDotNet472OrNewerInstalled());
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage(SetupMessage(msgWizardPreparing), SetupMessage(msgPreparingDesc), nil);
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  S: String;
begin
  RefreshPrerequisiteState();
  S := '';
  if MemoDirInfo <> '' then
    S := S + MemoDirInfo + NewLine + NewLine;
  if MemoGroupInfo <> '' then
    S := S + MemoGroupInfo + NewLine + NewLine;
  if MemoTasksInfo <> '' then
    S := S + MemoTasksInfo + NewLine + NewLine;

  S := S + 'System Requirements Check:' + NewLine;
  if IsDotNet472OrNewerInstalled() then
    S := S + Space + '.NET Framework 4.7.2+: Detected (OK)' + NewLine
  else if NeedDotNet48 then
    S := S + Space + '.NET Framework 4.8: Will download & install automatically' + NewLine
  else
    S := S + Space + '.NET Framework 4.7.2+: Not detected (run installer as Administrator to auto-install)' + NewLine;

  if IsVCRedistX64Installed() then
    S := S + Space + 'Visual C++ 2015-2022 x64: Detected (OK)' + NewLine
  else if NeedVCRedist then
    S := S + Space + 'Visual C++ 2015-2022 x64: Will download & install automatically' + NewLine
  else
    S := S + Space + 'Visual C++ Runtime: Bundled portable DLLs will be used (OK)' + NewLine;

  if not NeedWebView2 then
    S := S + Space + 'Microsoft Edge WebView2 Runtime: Detected (OK)'
  else
    S := S + Space + 'Microsoft Edge WebView2 Runtime: Will download & install automatically';

  Result := S;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = wpReady then
  begin
    RefreshPrerequisiteState();
    if NeedWebView2 or NeedVCRedist or NeedDotNet48 then
    begin
      DownloadPage.Clear;
      if NeedDotNet48 then
        DownloadPage.Add('https://go.microsoft.com/fwlink/?LinkId=2085155', 'ndp48-web.exe', '');
      if NeedVCRedist then
        DownloadPage.Add('https://aka.ms/vs/17/release/vc_redist.x64.exe', 'vc_redist.x64.exe', '');
      if NeedWebView2 then
        DownloadPage.Add('https://go.microsoft.com/fwlink/p/?LinkId=2124703', 'MicrosoftEdgeWebview2Setup.exe', '');

      DownloadPage.Show;
      try
        try
          DownloadPage.Download;
          Result := True;
        except
          if DownloadPage.AbortedByUser then
          begin
            Log('Prerequisite download cancelled by user.');
            Result := False;
          end
          else
          begin
            Result := SuppressibleMsgBox(
              'Could not download one or more Microsoft runtime components (check your internet connection).' + #13#10 + #13#10 +
              'Do you want to continue installing AT Launcher anyway?',
              mbConfirmation, MB_YESNO, IDYES
            ) = IDYES;
          end;
        end;
      finally
        DownloadPage.Hide;
      end;
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
  InstallerPath: String;
begin
  Result := '';

  InstallerPath := ExpandConstant('{tmp}\ndp48-web.exe');
  if NeedDotNet48 and FileExists(InstallerPath) then
  begin
    WizardForm.StatusLabel.Caption := 'Installing Microsoft .NET Framework 4.8...';
    Exec(InstallerPath, '/q /norestart', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    if ResultCode = 3010 then
      NeedsRestart := True;
  end;

  InstallerPath := ExpandConstant('{tmp}\vc_redist.x64.exe');
  if NeedVCRedist and FileExists(InstallerPath) then
  begin
    WizardForm.StatusLabel.Caption := 'Installing Microsoft Visual C++ 2015-2022 Runtime (x64)...';
    Exec(InstallerPath, '/install /quiet /norestart', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    if ResultCode = 3010 then
      NeedsRestart := True;
  end;

  InstallerPath := ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe');
  if NeedWebView2 and FileExists(InstallerPath) then
  begin
    WizardForm.StatusLabel.Caption := 'Installing Microsoft Edge WebView2 Runtime...';
    Exec(InstallerPath, '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  end;
end;
