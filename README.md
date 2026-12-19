# 个人投研工作台（yikai-workspace）

用 git 管理代码、配置和研究笔记的个人投研工作台。

- **GitHub 私有仓库**：代码与笔记的唯一版本来源，所有变更通过 PR 审阅合并。
- **本地 clone（Windows，`D:\Claude Workspace`）**：实际运行取数、分析和回测。
- **数据与密钥不进 git**：密钥放 `.env`，原始数据放 `data/`（已忽略），研报原文放本地或网盘。

## 目录结构

```
yikai-workspace/
├── src/workbench/          # Python 代码包
│   ├── config.py           # 统一读取 settings.yaml 与 .env
│   ├── data_sources/       # 数据源接入（iFinD 等），每个数据源一个模块
│   ├── analysis/           # 指标计算、估值、回测等分析逻辑
│   └── utils/              # 通用工具
├── scripts/                # 可直接运行的入口脚本（定时任务调用这里）
├── config/                 # 非敏感配置（settings.yaml、watchlist.yaml）
├── notes/                  # 研究笔记（Markdown，纳入版本管理）
│   ├── companies/ industries/ macro/ daily/
│   └── templates/          # 笔记模板
├── data/                   # 本地数据（git 忽略）：raw/ processed/ cache/
├── output/                 # 报告、图表等产出（git 忽略）
├── tests/                  # 测试
├── .env.example            # 环境变量模板（复制为 .env 后填写）
├── requirements.txt        # 运行依赖
└── requirements-dev.txt    # 开发依赖（测试、lint、Jupyter）
```

**什么放进 git**：代码、配置、研究笔记、小体量结果表。
**什么不放进 git**：`.env` 及任何 token、`data/` 与 `output/` 下的数据、研报 PDF、Excel/Parquet 等大文件。

## 首次在本地安装（Windows PowerShell）

需要 Python 3.10+ 和 Git。

```powershell
cd "D:\Claude Workspace"
git clone https://github.com/kklovestudy/yikai-workspace.git
cd yikai-workspace

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pip install -e .

Copy-Item .env.example .env   # 然后用编辑器打开 .env 填写 iFinD token
pytest                        # 自检
```

> 如果 PowerShell 不允许运行激活脚本，先执行一次：
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

## 日常工作流

1. **提需求**：在项目里描述要做的功能或研究，由 Claude 在云端改代码并开 PR。
2. **审阅合并**：在 GitHub 上查看 PR 的改动，没问题就合并到 `main`。
3. **本地更新并运行**：

   ```powershell
   cd "D:\Claude Workspace\yikai-workspace"
   git pull
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements-dev.txt   # 依赖有变化时
   python scripts\<脚本名>.py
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
| `DATA_DIR` / `OUTPUT_DIR` | 可选，数据与产出目录，默认仓库内 `data/`、`output/` |
