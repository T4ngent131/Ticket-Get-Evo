; Ticket-Get Inno Setup 安装脚本
; 由 tools/build_exe.py --installer 自动调用

#ifndef MyAppVersion
  #define MyAppVersion "2.0.0"
#endif
#ifndef SourceDistDir
  #define SourceDistDir "..\dist\TicketBot"
#endif
#ifndef OutputDistDir
  #define OutputDistDir "..\dist"
#endif

[Setup]
AppId={{8E9B3C2A-6F41-4A7D-9E55-2C3B7E8F1A02}
AppName=Ticket-Get
AppVersion={#MyAppVersion}
AppPublisher=TicketBot
DefaultDirName={localappdata}\Programs\TicketBot
DefaultGroupName=Ticket-Get
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
AllowNoIcons=yes
OutputDir={#OutputDistDir}
OutputBaseFilename=TicketBot-Setup-{#MyAppVersion}
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\TicketBot.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=yes
ChangesAssociations=yes

[Languages]
#ifdef UseChinese
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
#else
Name: "english"; MessagesFile: "compiler:Default.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式(&D)"; GroupDescription: "附加任务:"

[Files]
Source: "{#SourceDistDir}\TicketBot.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDistDir}\ticketbot-api.exe"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "{#SourceDistDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceDistDir}\adb\*"; DestDir: "{app}\adb"; Flags: ignoreversion recursesubdirs createallsubdirs
; 控件定位表：随版本同步更新内置定位表
Source: "..\selectors\*"; DestDir: "{app}\selectors"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Ticket-Get"; Filename: "{app}\TicketBot.exe"
Name: "{group}\Ticket-Get（演示模式）"; Filename: "{app}\TicketBot.exe"; Parameters: "--mock"
Name: "{group}\卸载 Ticket-Get"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Ticket-Get"; Filename: "{app}\TicketBot.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\TicketBot.exe"; Description: "立即启动 Ticket-Get"; Flags: nowait postinstall skipifsilent
