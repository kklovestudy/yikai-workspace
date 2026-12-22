# 个人投研工作台（yikai-workspace）

用 git 管理代码、配置和研究笔记的个人投研工作台。

- **GitHub 私有仓库**：代码与笔记的唯一版本来源，所有变更通过 PR 审阅合并。
- **本地 clone（Windows，`D:\Claude Workspace`）**：实际运行取数、分析和回测。
- **数据与密钥不进 git**：密钥放 `.env`，原始数据放 `data/`（已忽略），研报原文放本地或网盘。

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
│   ├── config.py           # 研究脚本用：读取 settings.yaml 与 .env
│   ├── data_sources/       # 数据源接入（iFinD 等，工作台不调用）
│   ├── analysis/  utils/
├── frontend/               # React + TypeScript + Vite；dist/ 不进 git
├── start.bat / start.sh    # 一键启动（Windows / Mac·Linux·UOS）
├── scripts/                # 入口脚本，含 package_release.py（打发行包）
├── config/                 # 研究脚本的非敏感配置（settings.yaml、watchlist.yaml）
├── notes/                  # 研究笔记（Markdown，纳入版本管理）
├── docs/                   # PRD 与技术设计
├── demo/                   # 界面 Demo（前端开发的蓝本）
├── data/  output/          # 本地数据与产出（git 忽略）
├── tests/                  # pytest
├── pyproject.toml + uv.lock  # Python 依赖，由 uv 锁定
└── .python-version         # Python 3.12
```

**什么放进 git**：代码、配置、研究笔记、小体量结果表。
**什么不放进 git**：`.env` 及任何 token、`data/` 与 `output/` 下的数据、研报 PDF、Excel/Parquet 等大文件、`frontend/dist/`。

工作台运行时还会用到两个**不在本仓库里**的目录（技术设计第 5 节）：

- **工作区**：你的研究设置（股票池、数据源逻辑名、快照），位置在首次启动向导里自选，例如 `D:\投研工作区`，可以整个复制到别的电脑。
  其中 `history/ratings/` 每天留一份评级和目标价（CSV，可用 Excel 打开），丢了补不回来，请定期备份工作区。
- **本机环境目录**：`%LOCALAPPDATA%\InvestWorkbench\`，记这台电脑上的数据源路径和模型网关设置（`env.yaml`）、网关 Key（`gateway.secret`）、日志、缓存，不复制。

## 启动工作台

### 使用机（含第二台电脑）

1. 准备 `uv.exe`（[下载](https://docs.astral.sh/uv/getting-started/installation/)），放到发行包目录里或装到系统 PATH。
2. 解压发行包 `invest-workbench-<版本>.zip` 到任意目录。
3. 双击 `start.bat`。第一次会自动下载 Python 3.12 和锁定版本的依赖（窗口里能看到进度），之后几秒就能打开。
4. 按首次启动向导选择或新建工作区，再逐个“浏览…”登记看板取数表、财务工作台结果表、财务数据库、Obsidian 库。没有的可以跳过，对应应用会显示不可用。

第二台电脑按计时验收的完整步骤见 [docs/部署验收-第二台电脑.md](docs/部署验收-第二台电脑.md)。

退出请点网页右上角“退出工作台”，或在程序目录运行 `.venv\Scripts\python.exe -m workbench stop`。
**更新程序（解压新包或 `git pull`）前先退出工作台**，否则 Windows 会占用依赖文件，导致 `uv sync` 失败。

直接关窗口后台服务会继续运行，再双击 `start.bat` 会直接打开窗口。
启动失败时 `start.bat` 会停住并打印启动日志最后 20 行，完整日志在 `%LOCALAPPDATA%\InvestWorkbench\logs\`。

> 公司网络下载 PyPI 或 Python 慢时，可以在命令行里先设置镜像，再在同一个窗口运行 `start.bat`：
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
uv run pytest; uv run ruff check .        # 后端
cd frontend; npm test; cd ..              # 前端
cd frontend; npm run build; npm run e2e; cd ..  # 页面冒烟测试（第一次先 npx playwright install chromium）
uv run python scripts/package_release.py  # 生成 output/invest-workbench-<版本>.zip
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

## 密钥配置

所有密钥只写在仓库根目录的 `.env` 中（已被 `.gitignore` 忽略），代码通过
`workbench.config.get_secret("变量名")` 读取，缺失时会提示去 `.env` 填写。
不要把 token 写进代码、配置文件、提交信息，也不要发到聊天里。

| 变量 | 说明 |
| --- | --- |
| `IFIND_REFRESH_TOKEN` | iFinD 数据接口 refresh_token，在 [官网](https://quantapi.10jqka.com.cn) 账号详情获取 |
| `IFIND_ACCESS_TOKEN` | 可选，已有有效 access_token 时填写 |
| `WORKBENCH_GATEWAY_API_KEY` | 可选，本机模型网关的 Key。要设成系统环境变量，写在 `.env` 里工作台读不到；也可以在数据中心填写 |
| `DATA_DIR` / `OUTPUT_DIR` | 可选，数据与产出目录，默认仓库内 `data/`、`output/` |
