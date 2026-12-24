# 个人投研工作台

本机运行的投研网页：FastAPI 后端（`src/workbench/`）加 React 前端（`frontend/`），只供一个人用，主力机是 Windows。
页面文字、注释、提交说明和 PR 都用中文。安装和启动见 `README.md`，现在怎么工作见 `docs/tech/现状说明.md`，为什么这样定见 `docs/tech/决策记录.md`；文档和代码不一致时以代码为准，并顺手改文档。代码注释里的“技术设计 6.5”指现状说明的同号小节，改文档时不要改节号。

## 不能碰的线

- **外部数据只读**：Obsidian 库、`finance.duckdb`、各类 Excel、wb 结果目录，任何功能都不写回。DuckDB 用 `read_only=True` 打开。
  唯一例外是 `modules/wb/` 的四个按钮：“更新财务数据”（用户 2026-12-22 同意），“更新筹码数据”“补历史数据”“保存并重新计算”（用户 2026-12-23 要求把财务工作台剩下的功能全部搬来）。只在用户点按钮时写 `finance.duckdb` 和“财务工作台”文件夹，其中“保存并重新计算”只写《参数设置.xlsx》。必须先在副本上算，结果通过检查、原文件备份好之后才替换。自动运行的任务不能写；扩大范围要重新问。
- **数据不出本机**：服务只监听 `127.0.0.1`；公网请求只带证券代码。要把任何内容发给外部服务（包括大模型），先问用户。
  唯一例外是投研助手（`modules/assistant/`，给任意 AI 工具用的 MCP 接口，查询只读）：用户 2026-12-22 同意最多开放自己的研究笔记和公告原文，默认关闭；扩大范围要重新问。
  接口另可触发 `mkt.fetch` 和 `kb.scan` 两类任务（2026-12-24 按用户“让其他 AI 接入 MCP 设定时任务”加的，单独开关、默认关、不返回数据内容）；要多开任务先问用户。
- **工作台自己不调用大模型**（用户 2026-12-23 决定去掉 AI 网关、不做 AI 副驾）：要用 AI，就让用户手上的 AI 工具通过投研助手来读。
- **密钥和真实数据不进仓库**：测试样本自己造，不用真实持仓、评级、研报或 Wind 数据。对账报告也只留本机。
- **`modules/board/engine.py` 的计算逐字保留**，口径以它为准。确实要改，先在主力机上用 `scripts/reconcile_board.py` 对账。
- **财务筛选、兑现率、PB-ROE 双低和筹码只有一套计算**，就是 `modules/wb/core/`，从财务工作台逐字搬来，其他模块只读取它的结果。改计算前先用真实数据的副本和改之前的结果逐项对账。

## 投研口径

- 币种换算一律走 `modules/mkt/currency.py`；目标价和现价币种不同就不算空间。
- 日线存不复权价，目标价也和不复权价比。凡是跨日期用价格做比例的，都要考虑送转和拆股，见 `modules/mkt/exright.py`。
- 估值固定用 PE-TTM、PB-MRQ，主源是东方财富；备用源的数据要打标，不参与历史分位。
- 交易日只用 `calendar.py` 判断。每年 11 月国务院公布放假安排后，更新 `resources/calendars/` 里下一年的表，并加核对测试。
- 证券代码用 `600519.SH`、`0700.HK` 这种写法，转换走 `modules/mkt/codes.py`。

## 数据写入

- 管道写数据集只通过 `ctx.stage()` 和 `ctx.finish()`，由任务框架统一生效，不直接写 `snapshots/`。
- **宁可停下，不要静默出错。** 缺数据、只成功一部分、读到更旧的数据时，保留旧数据，并让用户在页面或任务摘要里看到。拿不准是否该覆盖时，用 `ctx.warn()` 等人工确认；不能读就抛 `TaskBlocked`。
- 算不出的数字显示为空并写明原因，不用 0 或估计值顶替。
- 工作区的 `history/` 是补不回来的历史，任何代码都不删除、不清理；加列可以，改列名或含义不行。

## 改代码

```bash
uv sync
uv run ruff check . && uv run mypy && uv run pytest -q            # 后端，全量约半分钟
cd frontend && npm ci && npm run lint && npm test && npm run build # 前端，build 含类型检查
npm run e2e                                        # 先 build；用合成样本打开每个页面（第一次要 npx playwright install chromium）
```

- 修问题先写能复现的测试，再改代码。不跳过、不删除测试来换取通过。
- 代码要能在 Windows 上跑：路径用 `pathlib`，文件读写写明 `encoding="utf-8"`，整份覆盖用 `utils/fileio.py` 的 `atomic_write_text`。
- 改了后端的请求、返回模型，运行 `uv run python scripts/gen_api_types.py` 重新生成 `frontend/src/api/schema.gen.ts`，不手改；CI 会核对。直接返回字典的接口，先改 `api/schemas.py` 里的结构，测试会核对它和实际返回一致。
- 前端构建目标是 Chrome 87，不用 `color-mix()`、`light-dark()` 这类新 CSS。
- `scripts/reconcile_*.py` 要用真实数据，只能在主力机上跑。没跑过就在 PR 里写明，不要说已对账。
- 一个 PR 只做一件事。提交前专门检查四种情况：除权、币种、缺数据、中途失败。
