#define MyAppName "SnapSort"
#define MyAppVersion "0.1.0"
#define MyAppPublisher "SnapSort"
#define MyAppExeName "SnapSort.exe"
#define FirewallRule "SnapSort LAN Upload"

[Setup]
AppId={{6C2F0E1A-9B7D-4F23-9D2E-3B0A7C51E8F4}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\dist\installer
OutputBaseFilename=SnapSort-Setup-{#MyAppVersion}
SetupIconFile=SnapSort.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
CloseApplicationsFilter={#MyAppExeName}
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
SetupAppTitle=安装 SnapSort
SetupWindowTitle=安装 SnapSort %1
UninstallAppTitle=卸载 SnapSort
WelcomeLabel1=欢迎使用 SnapSort 安装向导
WelcomeLabel2=此向导将在您的电脑上安装 [name/ver]。%n%n建议关闭其他应用程序后继续。
SelectDirDesc=选择 SnapSort 的安装位置。
SelectDirLabel3=安装程序将把 [name] 安装到以下文件夹。
SelectDirBrowseLabel=点击“下一步”继续；如需更换位置，请点击“浏览”。
SelectTasksDesc=选择要执行的附加任务。
SelectTasksLabel2=请选择安装程序需要执行的附加任务，然后点击“下一步”。
ReadyLabel1=安装程序已准备好，即将开始安装 [name]。
ReadyLabel2a=点击“安装”开始安装，或点击“上一步”检查设置。
InstallingLabel=正在安装 [name]，请稍候…
FinishedHeadingLabel=SnapSort 安装完成
FinishedLabel=SnapSort 已安装到您的电脑。点击“完成”退出向导。
ClickNext=下一步(&N) >
ClickInstall=安装(&I)
ClickFinish=完成(&F)
CreateDesktopIcon=创建桌面快捷方式(&D)
AdditionalIcons=附加快捷方式：
LaunchProgram=启动 %1

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\SnapSort\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""{#FirewallRule}"" dir=in action=allow program=""{app}\{#MyAppExeName}"" enable=yes profile=private,domain"; Flags: runhidden; StatusMsg: "Configuring Windows Firewall for phone upload..."
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#FirewallRule}"""; Flags: runhidden; RunOnceId: "RemoveFirewall"
