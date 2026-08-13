#define MyAppName "DeepSeek Companion MultiProvider"
#define MyAppVersion "0.5.1"
#define MyAppPublisher "DeepSeek Companion"
#define MyAppExeName "DeepSeekCompanionMultiProvider.exe"

[Setup]
AppId={{B641321B-DA23-4BF9-91B5-8F59071FB109}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\DeepSeekCompanionMultiProvider
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist-installer
OutputBaseFilename=DeepSeekCompanionMultiProvider-Setup-{#MyAppVersion}
SetupIconFile=..\app\resources\whale-icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} 安装程序

[Tasks]
Name: "desktopicon"; Description: "建立桌面捷径"; GroupDescription: "其他选项："; Flags: unchecked

[Files]
Source: "..\dist\DeepSeekCompanionMultiProvider\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 故意不删除 %APPDATA%\DeepSeekCompanionMultiProvider，避免卸载或升级时丢失聊天、设定与安全凭据。
