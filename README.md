# 个人投研工作台（yikai-workspace）

用 git 管理代码、配置和研究笔记的个人投研工作台。

- **GitHub 私有仓库**：代码与笔记的唯一版本来源，所有变更通过 PR 审阅合并。
- **本地 clone（Windows，`D:\Claude Workspace`）**：实际运行取数、分析和回测。
- **数据与密钥不进 git**：研究数据在工作区目录，研报原文放本地或网盘。

## 目录结构

```
yikai-workspace/
├── src/workbench/          # Python 代码包
│   ├── server.py           # 工作台后端入口（FastAPI，只监听 127.0.0.1）
│   ├── launcher.py         # python -m workbench start / serve / stop / mcp / assistant
│   ├── api/                # REST 接口（/api/...）
│   ├── env.py              # 本机环境目录与 env.yaml
│   ├── workspace.py        # 工作区目录与 workspace.yaml
│   ├── security.py         # Host / Origin / 启动令牌校验
│   ├── osbridge/           # 本机桥接（路径选择弹窗用的目录浏览）
│   ├── modules/            # 各应用：board 看板、fin 财务、kb 知识库、mkt 行情、docs 文档库
│   ├── tasks/  datasets/   # 任务框架、带版本的数据集
│   └── utils/
├── frontend/               # React + TypeScript + Vite；dist/ 不进 git
├── start.bat / start.sh    # 一键启动（Windows / Mac·Linux·UOS）
├── scripts/                # 入口脚本，含 package_release.py（打发行包）
├── notes/                  # 研究笔记（Markdown，纳入版本管理）
├── docs/                   # 现状说明、决策记录、PRD；旧文档在 归档/
├── demo/                   # 界面 Demo（前端开发的蓝本）
├── output/                 # 发行包等本地产出（git 忽略）
├── tests/                  # pytest
├── pyproject.toml + uv.lock  # Python 依赖，由 uv 锁定
└── .python-version         # Python 3.12
```

**什么放进 git**：代码、配置、研究笔记、小体量结果表。
**什么不放进 git**：任何密钥和 token、`output/` 下的产出、研报 PDF、Excel/Parquet 等大文件、`frontend/dist/`。

工作台运行时还会用到两个**不在本仓库里**的目录（[现状说明](docs/tech/现状说明.md)第 5 节）：

- **工作区**：你的研究设置（股票池、数据源逻辑名、快照），位置在首次启动向导里自选，例如 `D:\投研工作区`，可以整个复制到别的电脑。
  其中 `history/ratings/` 每天留一份评级和目标价（CSV，可用 Excel 打开），`history/quant/` 存量化策略每次调仓的持仓，`history/board/` 存看板每天的判断记录，丢了补不回来，请定期备份工作区。
- **本机环境目录**：`%LOCALAPPDATA%\InvestWorkbench\`，记这台电脑上的数据源路径和投研助手的开关（`env.yaml`）、日志、缓存，不复制。

## 启动工作台

### 使用机（含第二台电脑）

1. 在 [Releases](https://github.com/kklovestudy/yikai-workspace/releases) 下载最新的 `Investment-Research-Workbench-Setup-<版本>.exe`。
2. 双击运行，点“安装”。自带 Python 和全部依赖，安装不联网、不要管理员权限，只支持 64 位 Windows。
   装在 `%LOCALAPPDATA%\Programs\InvestWorkbench\`，桌面和开始菜单会多一个“投研工作台”图标，双击打开。
   程序没有代码签名：浏览器可能提示“不常下载”（选保留），运行时可能提示“Windows 已保护你的电脑”（点“更多信息”→“仍要运行”）。
   公司电脑如果不让运行 exe，用下面的压缩包。
3. 按首次启动向导选择或新建工作区，再逐个“浏览…”登记看板取数表、Wind 取数表、财务数据库、Obsidian 库。没有的可以跳过，对应应用会显示不可用。

第二台电脑按计时验收的完整步骤见 [docs/部署验收-第二台电脑.md](docs/部署验收-第二台电脑.md)。

退出请点网页右上角“退出工作台”，或在程序目录运行 `.venv\Scripts\python.exe -m workbench stop`。

**更新**：下载新版安装程序，直接双击覆盖安装。工作台开着时它会提示并让它退出；Codex、WorkBuddy、Claude 等连着工作台的 AI 工具占着文件时，它会请你先退出这些工具，不会装到一半。工作区、本机设置和笔记都不在程序目录里，安装、更新、卸载（系统的“已安装的应用”里）都不动它们。

**从压缩包版换过来**：直接运行安装程序，原来的工作区和数据源设置会自动接上。如果接过 AI 工具，到数据中心的“连接 AI 工具”重新复制一次配置（程序换了位置，之后更新不用再复制）。确认能用后，旧的解压目录可以删掉；删之前先看一眼工作区是不是建在它里面。

**退回版本**：每次合并到 `main` 且检查通过后，会自动生成一个按日期编号的版本（如 `v2026.12.22`）。新版有问题时，下载旧版安装程序直接装上即可。窗口右下角显示当前版本号。

**压缩包（备用）**：每个版本同时附有 `invest-workbench-<版本>.zip`。整个解压到任意目录（不要在压缩包里直接双击），双击 `start.bat`，第一次会用包里的文件装好运行环境。更新时先退出工作台，把新包解压到新目录。

直接关窗口后台服务会继续运行，再双击桌面图标会直接打开窗口。用压缩包更新后第一次请用 `start.bat` 启动，它会装好新的依赖，并把桌面图标指向新目录。
启动失败时，从桌面图标打开的会弹窗说明原因，`start.bat` 会停住并打印启动日志最后 20 行，完整日志在 `%LOCALAPPDATA%\InvestWorkbench\logs\`。

> 从 git 仓库启动（开发机）时要联网装依赖，下载 PyPI 或 Python 慢可以在命令行里先设置镜像，再在同一个窗口运行 `start.bat`：
> `set UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple/`

### 让 AI 工具查询工作台（投研助手）

Codex、WorkBuddy、Pi、Claude 等支持 MCP 的工具可以只读查询你的研究笔记和公告原文；另有单独的开关让它们触发行情取数和笔记库扫描（可配合那些工具的定时任务）。默认都关闭。
在数据中心的“连接 AI 工具”里勾选开放的内容，再复制对应工具的配置。发送范围和外发记录见 [docs/tech/投研助手.md](docs/tech/投研助手.md)。

### 开发机

需要 Git、[uv](https://docs.astral.sh/uv/) 和 Node.js 22。

```powershell
cd "D:\Claude Workspace"
git clone https://github.com/kklovestudy/yikai-workspace.git
cd yikai-workspace
uv sync                      # 建 .venv，含开发依赖（pytest、ruff）
cd frontend; npm install; npm run build; cd ..
.\start.bat                  # 和使用机一样启动
```

改代码时前后端分开跑，前端热更新：

```powershell
uv run python -m workbench serve --dev --port 18765   # 终端 1：后端（开发模式放行 Vite 地址）
cd frontend; npm run dev                              # 终端 2：打开 http://localhost:5173
```

测试与打包：

```powershell
uv run pytest; uv run ruff check .; uv run mypy  # 后端
cd frontend; npm run lint; npm test; cd ..  # 前端
cd frontend; npm run build; npm run e2e; cd ..  # 页面冒烟测试（第一次先 npx playwright install chromium）
uv run python scripts/package_release.py  # 生成 output/invest-workbench-<版本>.zip（要联网下载随包的 Python 和依赖）
# 加 --installer 同时生成安装程序（要装 Inno Setup；脚本和实测脚本在 scripts/installer/）
```

研究脚本和 Notebook 需要的 matplotlib、jupyterlab 放在 `research` 依赖组：`uv sync --group research`。

## 日常工作流

1. **提需求**：在项目里描述要做的功能或研究，由 Claude 在云端改代码并开 PR。
2. **审阅合并**：在 GitHub 上查看 PR 的改动，没问题就合并到 `main`。
3. **本地更新并运行**：

   ```powershell
   cd "D:\Claude Workspace\yikai-workspace"
   git pull
   uv sync                                 # 依赖有变化时
   uv run python scripts\<脚本名>.py
   ```

4. **写研究笔记**：在 `notes/` 下按模板新建 Markdown，本地修改后可直接提交：

   ```powershell
   git add notes
   git commit -m "笔记：更新 XXX"
   git push
   ```
