; 投研工作台的 Windows 安装程序（Inno Setup）。由 scripts/package_release.py --installer 编译，
; 内容和同一版本的 zip 完全相同。装到当前用户的固定位置，不要管理员权限，不联网。
;
; 只动程序目录和图标。工作区、env.yaml、日志和缓存在别处（现状说明第 5 节），安装、更新、卸载都不碰。

[Setup]
AppId={{8E1B2F52-6C4D-4B7A-9C1E-3A5D7F0B2C94}
AppName=投研工作台
AppVersion={#AppVersion}
AppVerName=投研工作台 {#AppVersion}
VersionInfoVersion={#NumVersion}
VersionInfoDescription=投研工作台安装程序
VersionInfoProductName=投研工作台
; 位置固定：AI 工具里的接口配置写着这个目录下的 python，挪了就要重新配置
DefaultDirName={localappdata}\Programs\InvestWorkbench
PrivilegesRequired=lowest
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=yes
DisableReadyPage=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; 占用由下面的代码处理：不强行关掉别人的 AI 工具
CloseApplications=no
OutputDir={#OutDir}
; 下载到的文件名要看得出是什么软件。GitHub 会删掉附件名里的中文，所以用英文；AppId 和安装位置不随它变
OutputBaseFilename=Investment-Research-Workbench-Setup-{#AppVersion}
SetupIconFile={#Stage}\src\workbench\resources\workbench.ico
UninstallDisplayIcon={app}\src\workbench\resources\workbench.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes

[Languages]
Name: "zh"; MessagesFile: "{#LangFile}"

[InstallDelete]
; 覆盖更新前清掉整个旧程序，删掉的文件不能留下；.venv 每次用包里的依赖重装，装坏了再装一遍就好
Type: filesandordirs; Name: "{app}\src"
Type: filesandordirs; Name: "{app}\frontend"
Type: filesandordirs; Name: "{app}\wheels"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\.venv"

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
; 参数要和 shortcut.py 的 ARGS 一致，程序才认得这是自己的图标
Name: "{autodesktop}\投研工作台"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m workbench start"; WorkingDir: "{app}"; IconFilename: "{app}\src\workbench\resources\workbench.ico"
Name: "{autoprograms}\投研工作台"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m workbench start"; WorkingDir: "{app}"; IconFilename: "{app}\src\workbench\resources\workbench.ico"

[Run]
Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m workbench start"; WorkingDir: "{app}"; Description: "打开投研工作台"; Flags: postinstall nowait skipifsilent; Check: EnvironmentReady

[UninstallDelete]
; 安装后才生成的东西。只列程序自己的子目录，不整个删 {app}
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\src"
Type: filesandordirs; Name: "{app}\frontend"
Type: filesandordirs; Name: "{app}\wheels"
Type: filesandordirs; Name: "{app}\python"
Type: files; Name: "{app}\install.log"
Type: dirifempty; Name: "{app}"

[Code]
var
  EnvFailed: Boolean;

function EnvironmentReady: Boolean;
begin
  Result := not EnvFailed;
end;

function LockFile: String;
var
  Home: String;
begin
  Home := GetEnv('WORKBENCH_HOME');
  if Home = '' then
    Home := ExpandConstant('{localappdata}\InvestWorkbench');
  Result := Home + '\workbench.lock';
end;

{ 走和“退出工作台”相同的停机。读的是本机环境目录里的锁，所以从旧压缩包启动的那个也能停下。
  只是尽力而为：停没停下看后面的占用检查。环境装到一半时 stop 本身跑不起来，不能因此装不了也卸不掉 }
procedure StopWorkbench;
var
  Python: String;
  Code: Integer;
begin
  Python := ExpandConstant('{app}\.venv\Scripts\python.exe');
  if FileExists(Python) and FileExists(ExpandConstant('{app}\.venv\installed.txt')) then
  begin
    if not Exec(Python, '-m workbench stop', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code)
      or (Code <> 0) then
      Log('workbench stop 没有成功，代码 ' + IntToStr(Code));
  end;
end;

{ 正在运行的 exe 不许以写方式打开。只看改目录名不够：Windows 允许给正在运行程序的上级目录改名。
  AI 工具拉起的接口服务一定在运行下面某个 exe（venv 的 python 只是外壳，真正的进程是 python\ 里那个） }
function ExeRunning(const Folder: String): Boolean;
var
  Dir: String;
  Found: TFindRec;
  Stream: TFileStream;
begin
  Result := False;
  Dir := ExpandConstant('{app}\') + Folder;
  if not FindFirst(Dir + '*.exe', Found) then
    exit;
  try
    repeat
      if Pos('unins', Lowercase(Found.Name)) <> 1 then
      try
        Stream := TFileStream.Create(Dir + Found.Name, fmOpenReadWrite or fmShareDenyNone);
        Stream.Free;
      except
        Log('正在运行：' + Dir + Found.Name);
        Result := True;
      end;
    until Result or not FindNext(Found);
  finally
    FindClose(Found);
  end;
end;

{ 目录里有打开着的文件时 Windows 不许改名；改得动再改回来 }
function CanRename(const Name: String): Boolean;
var
  Dir: String;
  I: Integer;
begin
  Result := True;
  Dir := ExpandConstant('{app}\') + Name;
  if not DirExists(Dir) then
    exit;
  Result := RenameFile(Dir, Dir + '.check');
  if Result then
    for I := 1 to 20 do
    begin
      if RenameFile(Dir + '.check', Dir) then
        exit;
      Sleep(250);
    end;
end;

function FilesInUse: Boolean;
begin
  Result := ExeRunning('') or ExeRunning('python\') or ExeRunning('.venv\Scripts\')
    or not (CanRename('python') and CanRename('.venv'));
end;

{ 反复检查直到没人占用；用户放弃（静默安装直接算放弃）返回 False }
function WaitUntilFree: Boolean;
begin
  Result := True;
  while FilesInUse do
    if SuppressibleMsgBox('还有程序在使用工作台的文件，多半是 Codex、WorkBuddy、Claude 等连着工作台的 AI 工具，或工作台本身还没退出。'
      + #13#10#13#10 + '请完全退出它们，再点“重试”。', mbError, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY then
    begin
      Result := False;
      exit;
    end
    else
      { AI 工具可能刚在后台拉起了工作台（serve --headless），重试时再请它退出一次 }
      StopWorkbench;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if FileExists(LockFile) then
    if SuppressibleMsgBox('工作台可能还开着。继续安装会先让它退出，正在跑的任务会被停掉。',
      mbConfirmation, MB_OKCANCEL, IDOK) <> IDOK then
    begin
      Result := '安装已取消，没有改动任何文件。';
      exit;
    end;
  StopWorkbench;
  if not WaitUntilFree then
    Result := '工作台的文件还被占用，没有改动任何文件。退出工作台和 AI 工具后重新运行安装程序。';
end;

procedure InstallEnvironment;
var
  App, Command: String;
  Code: Integer;
begin
  App := ExpandConstant('{app}');
  WizardForm.StatusLabel.Caption := '正在安装运行环境（不联网，大约一两分钟）…';
  WizardForm.FilenameLabel.Caption := '';
  Command := '/s /c ""' + App + '\start.bat" --install-only > "' + App + '\install.log" 2>&1"';
  if not Exec(ExpandConstant('{cmd}'), Command, App, SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
  begin
    EnvFailed := True;
    Log('运行环境安装失败，代码 ' + IntToStr(Code));
    SuppressibleMsgBox('运行环境没有装成。请退出 AI 工具和杀毒软件的拦截后，重新运行安装程序。'
      + #13#10#13#10 + '详细信息在：' + App + '\install.log', mbCriticalError, MB_OK, IDOK);
  end
  else
    { 第一次从压缩包版换过来时，旧的那个可能还开着；不停掉的话图标打开的仍是它 }
    StopWorkbench;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    { 复制到一半取消会两头落空 }
    WizardForm.CancelButton.Enabled := False;
  if CurStep = ssPostInstall then
    InstallEnvironment;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and EnvFailed then
    WizardForm.FinishedLabel.Caption := '程序文件已经复制，但运行环境没有装成，现在还打不开。请重新运行安装程序。';
end;

function GetCustomSetupExitCode: Integer;
begin
  if EnvFailed then
    Result := 10
  else
    Result := 0;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  { 这一步在确认卸载之后、删任何文件之前 }
  if CurUninstallStep = usAppMutexCheck then
  begin
    StopWorkbench;
    if not WaitUntilFree then
      Abort;
  end;
end;
