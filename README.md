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
│   ├── launcher.py         # python -m workbench start / serve / stop / gateway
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
  其中 `history/ratings/` 每天留一份评级和目标价（CSV，可用 Excel 打开），`history/quant/` 存量化策略每次调仓的持仓，丢了补不回来，请定期备份工作区。
- **本机环境目录**：`%LOCALAPPDATA%\InvestWorkbench\`，记这台电脑上的数据源路径和模型网关设置（`env.yaml`）、网关 Key（`gateway.secret`）、日志、缓存，不复制。

## 启动工作台

### 使用机（含第二台电脑）

1. 把发行包 `invest-workbench-<版本>.zip` 整个解压到任意目录（不要在压缩包里直接双击）。包里自带 `uv.exe`、Python 和全部依赖，只支持 64 位 Windows。
2. 双击 `start.bat`。第一次会用包里的文件装好运行环境，不联网，之后几秒就能打开。
   启动成功后桌面会多一个“投研工作台”图标，以后双击它直接打开，不出现命令行窗口。
3. 按首次启动向导选择或新建工作区，再逐个“浏览…”登记看板取数表、Wind 取数表、财务数据库、Obsidian 库。没有的可以跳过，对应应用会显示不可用。

第二台电脑按计时验收的完整步骤见 [docs/部署验收-第二台电脑.md](docs/部署验收-第二台电脑.md)。

退出请点网页右上角“退出工作台”，或在程序目录运行 `.venv\Scripts\python.exe -m workbench stop`。
**更新程序（解压新包或 `git pull`）前先退出工作台**，否则 Windows 会占用依赖文件，导致安装失败。新包建议解压到新目录，旧目录确认不用后再删。

**下载和退回版本**：每次合并到 `main` 且检查通过后，会自动生成一个按日期编号的版本（如 `v2026.12.22`），在
[Releases](https://github.com/kklovestudy/yikai-workspace/releases) 下载对应的 zip。新版有问题时：先退出工作台，把旧版 zip 解压到
另一个目录，双击里面的 `start.bat`。工作区和本机设置不在程序目录里，退回版本不会动它们。窗口右下角显示当前版本号。

直接关窗口后台服务会继续运行，再双击桌面图标或 `start.bat` 会直接打开窗口。更新程序后第一次请用 `start.bat` 启动，它会装好新的依赖，并把桌面图标指向新目录。
启动失败时，从桌面图标打开的会弹窗说明原因，`start.bat` 会停住并打印启动日志最后 20 行，完整日志在 `%LOCALAPPDATA%\InvestWorkbench\logs\`。

> 从 git 仓库启动（开发机）时要联网装依赖，下载 PyPI 或 Python 慢可以在命令行里先设置镜像，再在同一个窗口运行 `start.bat`：
> `set UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple/`

### 让 Claude 查询工作台（投研助手）

Claude 可以只读查询你的研究笔记和公告原文，默认关闭。打开方法、发送范围和外发记录见 [docs/tech/投研助手.md](docs/tech/投研助手.md)。

### 接入本机 AI 模型网关（可选）

工作台可以连接你电脑上的 Magpie 或其他 OpenAI 兼容网关，默认关闭，在数据中心的“本机 AI 模型网关”里按三步设置。
接入步骤、隐私边界和调用记录见 [docs/tech/模型网关.md](docs/tech/模型网关.md)。应急关闭：`.venv\Scripts\python.exe -m workbench gateway off`。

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
