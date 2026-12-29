; Shogi_MCP Windows インストーラー定義 (Inno Setup 6)
; 対応原典: CN-APP-001, CN-APP-004, CN-APP-005

#ifndef MyAppVersion
  #define MyAppVersion "0.1.1"
#endif

#define MyAppName "Shogi_MCP"
#define MyAppPublisher "taketonnbo"
#define MyAppURL "https://github.com/taketonnbo/Shogi_MCP"
#define MyAppExeName "Shogi_MCP.exe"
; shogi-mcp-bridge.exe・shogi-mcp-engine.exe も [Files] の dist\Shogi_MCP\* 経由で {app} 直下へ同梱される

[Setup]
AppId={{9F2B7C6A-8D1E-4A5F-9B0C-3E4D5F6A7B8C}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=..\..\LICENSE
InfoAfterFile=..\..\dist\Shogi_MCP\THIRD_PARTY_LICENSES.txt
OutputDir=..\..\dist\installer
OutputBaseFilename=Shogi_MCP-Setup-{#MyAppVersion}
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
SetupIconFile=..\..\src\shogi_mcp\assets\branding\Shogi_MCP.ico
WizardImageFile=..\..\src\shogi_mcp\assets\branding\installer_wizard.bmp
WizardSmallImageFile=..\..\src\shogi_mcp\assets\branding\installer_wizard_small.bmp
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; PyInstaller --onedir 出力（Shogi_MCP.exe, shogi-mcp-bridge.exe, shogi-mcp-engine.exe, _internal\[PySide6.QtMultimedia・音声アセット・存在時TTSモデル含む], LICENSE, THIRD_PARTY_LICENSES.txt, licenses\[qt-lgpl-3.0, audio-assets\AUDIO_ASSETS_NOTICE.txt 等]）
Source: "..\..\dist\Shogi_MCP\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autoprograms}\{#MyAppName}\Third-Party Licenses"; Filename: "{app}\THIRD_PARTY_LICENSES.txt"
Name: "{autoprograms}\{#MyAppName}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
