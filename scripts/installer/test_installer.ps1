# 在一台干净的 Windows 上实测安装程序：从压缩包版换过来、覆盖更新、文件被占用、卸载。
# CI 用（pwsh，要管理员权限加防火墙规则）。它会在当前用户下安装再卸载，不要在平时用工作台的电脑上跑。
param([Parameter(Mandatory)][string]$Setup, [Parameter(Mandatory)][string]$Zip)

$ErrorActionPreference = "Stop"
if (-not $env:CI) { throw "只在 CI 的临时机器上运行：它会停掉正在运行的工作台、改桌面图标" }

$root = "$env:RUNNER_TEMP\安装 测试"
$app = "$root\InvestWorkbench"
$ws = "$root\我的工作区"
$env:WORKBENCH_HOME = "$root\home"
$env:WORKBENCH_NO_BROWSER = "1"
$env:WORKBENCH_NO_PAUSE = "1"
$env:UV_CACHE_DIR = "$root\empty-cache"
New-Item -ItemType Directory -Force $root | Out-Null

function Assert($cond, $message) { if (-not $cond) { throw $message } }

function Get-Health {
    $lock = Get-Content "$env:WORKBENCH_HOME\workbench.lock" | ConvertFrom-Json
    Invoke-RestMethod -NoProxy "http://127.0.0.1:$($lock.port)/api/health"
}

function Start-Workbench($dir) {
    & "$dir\.venv\Scripts\python.exe" -m workbench start --no-browser
    Assert ($LASTEXITCODE -eq 0) "启动失败：$dir"
    Assert ((Get-Health).app -eq "invest-workbench") "health check failed"
}

function Invoke-Setup($name) {
    $log = "$root\$name.log"
    $p = Start-Process $Setup -Wait -PassThru -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=`"$app`"", "/LOG=`"$log`""
    Write-Host "$name：安装程序退出码 $($p.ExitCode)"
    # 函数里的输出都会算进返回值，日志要直接打到屏幕上
    Get-Content $log -Tail 30 | Out-Host
    Get-Content "$app\install.log" -ErrorAction SilentlyContinue | Out-Host
    return $p.ExitCode
}

function Invoke-Uninstall {
    Start-Process "$app\unins000.exe" -Wait -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=`"$root\uninstall.log`""
    Get-Content "$root\uninstall.log" -Tail 20 | Out-Host
}

# 用户数据的指纹：env.yaml 和整个工作区。工作台自己可能在工作区里新增文件，原有的一个都不能变
function Get-UserData {
    @("$env:WORKBENCH_HOME\env.yaml") + @((Get-ChildItem $ws -Recurse -File -Force).FullName) |
        ForEach-Object { "$_ $((Get-FileHash -LiteralPath $_).Hash)" }
}

function Assert-UserData($message) {
    $now = @(Get-UserData)
    $lost = @($data | Where-Object { $now -notcontains $_ })
    Assert ($lost.Count -eq 0) "$message：$($lost -join '; ')"
}

# 安装全程不许联网
foreach ($exe in "uv.exe", "python\python.exe", "python\pythonw.exe") {
    New-NetFirewallRule -DisplayName "block installed $exe" -Direction Outbound -Action Block -Program "$app\$exe" | Out-Null
}

Write-Host "== 原来用的是压缩包版，工作台还开着"
Expand-Archive $Zip "$root\zip"
$old = (Get-ChildItem "$root\zip" -Directory)[0].FullName
cmd /c "`"$old\start.bat`""
Assert ($LASTEXITCODE -eq 0) "压缩包版启动失败"
$env:SAMPLE_WS = $ws
& "$old\.venv\Scripts\python.exe" -c "import os; from pathlib import Path; from workbench.workspace import create_workspace; from workbench.env import update_env; ws = Path(os.environ['SAMPLE_WS']); create_workspace(ws); update_env(workspace=str(ws))"
Assert ($LASTEXITCODE -eq 0) "建样本工作区失败"
New-Item -ItemType Directory -Force "$ws\history\ratings" | Out-Null
Set-Content "$ws\history\ratings\sample.csv" "不能丢" -Encoding utf8
$data = Get-UserData

Write-Host "== 第一次安装"
Assert ((Invoke-Setup "install") -eq 0) "安装失败"
Assert (Test-Path "$app\.venv\installed.txt") "运行环境没有装好"
Assert (-not (Test-Path "$env:WORKBENCH_HOME\workbench.lock")) "旧的压缩包版没有被停掉"
$desktop = Join-Path ([Environment]::GetFolderPath("Desktop")) "投研工作台.lnk"
$menu = Join-Path ([Environment]::GetFolderPath("Programs")) "投研工作台.lnk"
Assert ((Test-Path $desktop) -and (Test-Path $menu)) "没有建图标"
$link = (New-Object -ComObject Shell.Application).Namespace((Split-Path $desktop)).ParseName((Split-Path $desktop -Leaf)).GetLink
Assert ($link.Path -like "*\InvestWorkbench\.venv\Scripts\pythonw.exe") "图标指向不对：$($link.Path)"
Start-Workbench $app
Assert-UserData "安装动了用户数据"

Write-Host "== 开着工作台覆盖更新"
Set-Content "$app\src\workbench\removed_in_new_version.py" "x = 1"
Assert ((Invoke-Setup "upgrade") -eq 0) "覆盖更新失败"
Assert (-not (Test-Path "$app\src\workbench\removed_in_new_version.py")) "旧版本的文件没有清掉"
Start-Workbench $app
& "$app\.venv\Scripts\python.exe" -m workbench stop
Assert-UserData "更新动了用户数据"

Write-Host "== AI 工具在后台拉起的工作台开着时覆盖更新"
$headless = Start-Process "$app\.venv\Scripts\pythonw.exe" -PassThru -ArgumentList "-m", "workbench", "serve", "--headless"
for ($i = 0; $i -lt 60 -and -not (Test-Path "$env:WORKBENCH_HOME\workbench.lock"); $i++) { Start-Sleep 1 }
Assert ((Get-Health).app -eq "invest-workbench") "后台实例没有起来"
Assert ((Invoke-Setup "headless") -eq 0) "后台实例开着时更新失败"
Assert ($headless.WaitForExit(30000)) "后台实例没有退出"
Assert (-not (Test-Path "$env:WORKBENCH_HOME\workbench.lock")) "后台实例的锁还在"

Write-Host "== 运行环境坏了，再装一遍能修好"
Remove-Item "$app\.venv\Lib\site-packages\workbench.pth"
Assert ((Invoke-Setup "repair") -eq 0) "环境坏了之后装不回去"
Start-Workbench $app
& "$app\.venv\Scripts\python.exe" -m workbench stop

Write-Host "== AI 工具占着程序目录时，更新和卸载都要原样退出"
$busy = Start-Process "$app\.venv\Scripts\python.exe" -PassThru -WindowStyle Hidden -ArgumentList "-c", "`"import time; time.sleep(600)`""
try {
    Start-Sleep 3
    Set-Content "$app\src\workbench\marker.py" "x = 1"
    # 7 是动手之前就停下；5 是复制到一半失败再回滚，那样已经删过旧文件了
    $code = Invoke-Setup "busy"
    Assert ($code -eq 7) "文件被占用时安装没有在动手前停下，退出码 $code"
    Assert (Test-Path "$app\src\workbench\marker.py") "停下之前已经删了文件"
    Invoke-Uninstall
    Assert ((Test-Path "$app\src\workbench\marker.py") -and (Test-Path "$app\.venv\installed.txt") -and (Test-Path "$app\unins000.exe")) "文件被占用时卸载没有停下"
    Assert (Test-Path $desktop) "卸载停下了，图标却没了"
    Assert (-not $busy.HasExited) "占用的程序被强行结束了"
} finally {
    taskkill /PID $busy.Id /T /F | Out-Null
}
Remove-Item "$app\src\workbench\marker.py"
Start-Workbench $app

Write-Host "== 开着工作台卸载"
Invoke-Uninstall
# 卸载程序删自己要稍晚一点
for ($i = 0; $i -lt 30 -and (Test-Path $app); $i++) { Start-Sleep 1 }
Assert (-not (Test-Path $app)) "程序目录没有删干净：$(Get-ChildItem $app -Force -ErrorAction SilentlyContinue)"
Assert (-not ((Test-Path $desktop) -or (Test-Path $menu))) "图标没有删掉"
Assert-UserData "卸载动了用户数据"
Write-Host "安装程序测试通过"
