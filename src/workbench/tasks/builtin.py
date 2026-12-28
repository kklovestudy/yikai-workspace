"""内置任务。

- board.build：生成A股看板（M1），占用检测 → 整份读取 → 契约校验 → engine.py 计算 →
  写 board.overview / rotation / style / topic 四个分页数据集，见 modules/board/pipeline.py；
- fin.import：读取财务结果（M2），按契约读 wb 导出的 Parquet 结果表 → 写 fin.* 数据集和
  标的主数据 ref.security_master，见 modules/fin/pipeline.py；
- fin.update：更新财务数据，把刷新好的 Wind 取数表写进 finance.duckdb 并重新计算；fin.build：只用数据库生成
  财务结果，换了新的数据库时自动运行。见 modules/wb/pipeline.py；
- quant.compute：计算量化策略名单，只读 finance.duckdb → 每个策略一个 quant.<id> 数据集，生效后把正式调仓的
  持仓存进工作区 history/quant/，见 modules/quant/pipeline.py；
- kb.scan：扫描研究知识库（M3），只读各 Obsidian 库第一层公司目录的公司主页和边际变化 →
  写 kb.* 数据集（公司档案、边际变化、催化剂、待补清单），见 modules/kb/pipeline.py；
- mkt.fetch：行情与汇率取数（6.5），自选 ∪ 覆盖池的日线、当日估值和 HKD/CNY、USD/CNY，
  多源换源、缺几天补几天，见 modules/mkt/pipeline.py；个股页“临时拉取”也走它；
- fin.import、kb.scan、mkt.fetch 生效后都会更新当天的评级快照，见 modules/kb/history.py，
  并更新给别的程序用的 config/pools/股票池.csv，见 modules/mkt/pool.py；
- docs.import：文档导入（6.6），把上传暂存区里的文件按 SHA-256 去重后复制进工作区 files/，
  写 config/docs_index.json，见 modules/docs/pipeline.py；
- board.contract_check：看板取数表契约校验（占用检测 → 整份读取 → 17 张表的表头与关键列核对），
  不写数据集，结果在任务中心看；生成看板时同样的检查是前置步骤；
- demo.sample：演示任务，分步写一个小数据集 demo.sample，可模拟警告级，用来走通
  进度、日志、取消、等待确认和回滚。
"""

from __future__ import annotations

import datetime as dt
import random

from workbench.modules.board import journal
from workbench.modules.board.pipeline import board_build
from workbench.modules.docs.pipeline import docs_import
from workbench.modules.fin.pipeline import fin_import
from workbench.modules.kb import history
from workbench.modules.kb.pipeline import kb_scan
from workbench.modules.mkt import pool
from workbench.modules.mkt.pipeline import mkt_fetch
from workbench.modules.quant.pipeline import quant_compute, save_holdings
from workbench.modules.wb.pipeline import (
    fin_build,
    fin_chip,
    fin_export,
    fin_params,
    fin_pbroe,
    fin_report,
    fin_update,
    lack_wind,
)
from workbench.tasks.manager import TaskBlocked, TaskContext, TaskDef


def board_contract_check(ctx: TaskContext) -> None:
    from workbench.contracts.board_xlsx import PAGES, check_workbook, load_rows
    from workbench.sources.excel import check_excel_busy

    path = ctx.source_path("board_xlsx")
    if not path or not path.is_file():
        raise TaskBlocked("本机没有登记看板取数表，或文件不存在")
    ctx.progress(5, "检查文件是否被 Excel 占用")
    busy = check_excel_busy(path)
    if busy.busy:
        raise TaskBlocked(busy.detail)
    if busy.detail:
        ctx.log(busy.detail, "warn")
    ctx.check_cancel()
    ctx.progress(15, f"读取 {path.name}（openpyxl 只读，取缓存值）")
    sheets = load_rows(path)
    ctx.check_cancel()
    ctx.progress(70, "核对 17 张分表的表头与关键列")
    rep = check_workbook(sheets)
    for s in rep.sheets:
        rows = "，".join(f"{k} {v} 行" for k, v in s.rows.items())
        ctx.log(f"[{PAGES[s.page]}] {s.sheet}：{rows}；最新 {s.last_date or '—'}")
    for i in rep.issues:
        if i.level == "info":
            ctx.log(str(i))
    if rep.blocking:
        raise TaskBlocked(
            f"看板取数表有 {len(rep.blocking)} 处不符合契约，M1 生成看板时会阻断",
            [str(i) for i in rep.blocking],
        )
    # “最新数据日期”以万得全A 收盘价为准（交易日）；EDB 宏观表会按日历日填到周末
    anchor = next((s for s in rep.sheets if s.sheet == "万得全A"), None)
    latest = (anchor.last_date if anchor else None) or "—"
    ctx.set_summary(f"17 张分表结构符合契约 · 最新数据日期 {latest}")
    ctx.progress(100, "契约校验通过")


def demo_sample(ctx: TaskContext) -> None:
    import pandas as pd

    delay = min(3.0, max(0.0, float(ctx.params.get("delay", 0.6))))
    warn = bool(ctx.params.get("warn", False))
    steps = ["探测数据源", "刷新检测", "读取", "校验", "写暂存版本"]
    for i, step in enumerate(steps[:-1]):
        ctx.progress(i * 100 / len(steps), step)
        ctx.log(f"步骤 {i + 1}/{len(steps)}：{step}")
        ctx.sleep(delay)
    ctx.progress(80, steps[-1])
    rng = random.Random()
    start = dt.date.today() - dt.timedelta(days=29)
    df = pd.DataFrame(
        {
            "date": [start + dt.timedelta(days=k) for k in range(30)],
            "value": [round(100 + rng.gauss(0, 3), 2) for _ in range(30)],
        }
    )
    if warn:
        df.loc[3, "value"] = 0.0
    sv = ctx.stage("demo.sample")
    df.to_parquet(sv.path / "data.parquet", index=False)
    ctx.finish(
        sv,
        rows=len(df),
        data_date=df["date"].max().isoformat(),
        summary="演示数据集（30 行随机数）",
        warnings=["第 4 行 value 为 0（模拟个别证券异常 0 值）"] if warn else [],
    )
    ctx.sleep(delay)
    ctx.set_summary(f"写入 demo.sample {sv.version}，{len(df)} 行")
    ctx.progress(100, "完成")


REGISTRY: dict[str, TaskDef] = {
    t.type: t
    for t in (
        TaskDef(
            type="board.build",
            label="生成A股看板",
            group="board",
            run=board_build,
            description="读 database01.xlsx，过契约校验后按 engine.py 原口径计算，"
            "写入总览与大势、行业轮动、风格与大类、行业专题 4 个分页"
            "，有「筹码面」时再写投资体系与八段并记下当天的判断",
            requires=("board_xlsx",),
            after=journal.capture,
        ),
        TaskDef(
            type="board.contract_check",
            label="看板取数表契约校验",
            group="board",
            run=board_contract_check,
            description="检查 database01.xlsx 是否被 Excel 占用，核对 17 张分表的表头位置和关键列，有错误值就列出位置",
            requires=("board_xlsx",),
        ),
        TaskDef(
            type="fin.update",
            label="更新财务数据",
            group="fin",
            run=fin_update,
            precheck=lack_wind,
            after=history.capture,
            then=(pool.after_task,),
            description="把刷新并保存好的 Wind 取数表写进财务数据库，重新计算财务筛选、兑现率、PB-ROE 和筹码，"
            "并更新网页。先在副本上算，成功后备份再替换，失败时原文件不动",
            requires=("finance_db",),
            params={"force": "忽略数据检查的疑问（个股数量变化大、缺总市值等）"},
        ),
        TaskDef(
            type="fin.build",
            label="从数据库生成财务结果",
            group="fin",
            run=fin_build,
            after=history.capture,
            then=(pool.after_task,),
            description="只用财务数据库算出网页数据，不改数据库。从另一台电脑复制来新的数据库后会自动运行",
            requires=("finance_db",),
        ),
        TaskDef(
            type="fin.import",
            label="读取财务结果（旧方式）",
            group="fin",
            run=fin_import,
            after=history.capture,
            then=(pool.after_task,),
            description="读 wb 导出的 Parquet 结果表（个股主表、季报跟踪、兑现率、PB-ROE、财务序列、筹码），"
            "按列名校验后写入财务筛选和个股一页通用的数据集，并更新标的主数据",
            requires=("wb_results",),
        ),
        TaskDef(
            type="fin.report",
            label="生成财务报告",
            group="fin",
            run=fin_report,
            description="按财务数据库现有数据生成个股或产业链的叙事报告，存进工作区 reports/，在财务筛选的“报告”页签看；"
            "数据库只读",
            requires=("finance_db",),
            params={"kind": "stock 个股，chain 产业链", "target": "股票代码或简称；产业链填申万一级行业或公司分组", "title": "产业链报告标题（可不填）"},
        ),
        TaskDef(
            type="fin.chip",
            label="更新筹码数据",
            group="fin",
            run=fin_chip,
            after=history.capture,
            then=(pool.after_task,),
            description="从 iFinD 和港交所取前十大流通股东、陆股通和南向持股，写进财务数据库并重新计算；写入前自动备份。"
            "港交所只保留近 12 个月，每个季度至少更新一次",
            requires=("finance_db",),
        ),
        TaskDef(
            type="fin.pbroe",
            label="补 PB-ROE 历史数据",
            group="fin",
            run=fin_pbroe,
            after=history.capture,
            then=(pool.after_task,),
            description="从 iFinD 补月末 PB、总市值和各季净利、净资产，只补缺的；改了 PB-ROE 的行业范围后用。"
            "一次最多 20 分钟，没补完再点一次会接着补",
            requires=("finance_db",),
        ),
        TaskDef(
            type="fin.export",
            label="导出财务数据",
            group="fin",
            run=fin_export,
            description="把财务数据库里的数据导成 Excel，存进工作区 exports/，在财务筛选的“导出”页签下载；数据库只读",
            requires=("finance_db",),
            params={"kind": "个股、财务截面、一致预期、行情、全部指标、筹码结构、Wind取数表-日常、Wind取数表-财报", "target": "个股和一致预期填股票，财务截面填报告期，行情填日期"},
        ),
        TaskDef(
            type="fin.params",
            label="修改财务参数",
            group="fin",
            run=fin_params,
            after=history.capture,
            then=(pool.after_task,),
            description="先在副本上按新参数算一遍，通过检查后才保存《参数设置.xlsx》并更新网页；上一版参数留在工作区 config/",
            requires=("finance_db",),
            params={"values": "参数键 → 取值", "biz": "股票 → 商业模式，空的表示去掉", "ignore_checks": "数据检查有疑问也保存"},
        ),
        TaskDef(
            type="quant.compute",
            label="计算量化策略名单",
            group="quant",
            run=quant_compute,
            after=save_holdings,
            description="读财务数据库，按 PB-ROE 和自由现金流两套规则选股，写入财务筛选的“量化策略”页签。"
            "只有 4、8、10 月底正式调仓，其余时候只提示会换谁；调仓记录存在工作区 history/quant",
            requires=("finance_db",),
        ),
        TaskDef(
            type="kb.scan",
            label="扫描研究知识库",
            group="kb",
            run=kb_scan,
            after=history.capture,
            then=(pool.after_task,),
            description="只读各 Obsidian 库第一层公司目录里的公司主页和边际变化，生成公司档案、评级表、"
            "催化剂与验证点、待补清单；文件没变时不写新版本",
            requires=("obsidian:*",),
            params={"full": "全量重扫（忽略解析缓存）"},
        ),
        TaskDef(
            type="mkt.fetch",
            label="行情与汇率取数",
            group="mkt",
            run=mkt_fetch,
            after=history.capture,
            then=(pool.after_task,),
            description="自选池和研究知识库覆盖池的日行情（东财 → 腾讯 → 新浪换源）、当日 PE-TTM / PB-MRQ"
            "（东财主源，换源打标）和 HKD/CNY、USD/CNY 中间价；缺几天补几天，新电脑回补 3 年",
            params={"codes": "只取这些代码（临时拉取，逗号分隔）", "fx": "是否取汇率（默认是）"},
        ),
        TaskDef(
            type="docs.import",
            label="文档导入",
            group="docs",
            run=docs_import,
            description="把拖入的 PDF、Word、Markdown 按文件指纹去重后复制进工作区文档库，写入文档元数据索引",
            params={"items": "待导入的暂存文件和元数据"},
        ),
        TaskDef(
            type="demo.sample",
            label="演示任务（M0 自检）",
            group="demo",
            run=demo_sample,
            description="分 5 步写一个 30 行的演示数据集，用来试进度、日志、取消、警告级确认和回滚",
            params={"warn": "模拟警告级（产出暂存，等待确认）", "delay": "每步等待秒数"},
        ),
    )
}
