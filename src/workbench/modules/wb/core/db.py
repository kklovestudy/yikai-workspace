"""DuckDB 底座：长表 + 快照。

设计原则
- 财务数据存“长表”（代码, 报告期, 指标, 值, 来源），新增指标只需在指标字典加一行，不改表结构。
- 一致预期、行情一律按“快照日期”存，永不覆盖历史——叙事变化（ΔL）分析依赖这些快照。
- 同一指标只认一个主来源；一致预期只用 Wind（领先预测 90 天）。
"""
from __future__ import annotations

import datetime as dt
import uuid
from contextlib import contextmanager

import duckdb

from . import paths

SCHEMA = """
create table if not exists security (
    code varchar primary key, name varchar, sw_l1 varchar, list_date date,
    is_st boolean, updated_at timestamp);

-- 已导入文件（按内容哈希去重，避免同一文件重复导入）
create table if not exists file_log (
    file_hash varchar primary key, file_name varchar, kind varchar, result varchar, imported_at timestamp);

-- 财务：报告期累计值（利润/现金流量表为年初至今累计，资产负债表为期末值），单位见指标字典（金额=亿元）
create table if not exists fin_fact (
    code varchar, period date, item varchar, value double, source varchar, fetched_at timestamp,
    primary key (code, period, item, source));

-- 行情快照（总市值、PB、股息率TTM、总股本、收盘价）
create table if not exists mkt_snap (
    code varchar, trade_date date, item varchar, value double, source varchar, fetched_at timestamp,
    primary key (code, trade_date, item, source));

-- 一致预期快照：asof_date = 预期截止日；fiscal_year = 预测年度；item = np_mean/np_std/dps_mean
create table if not exists cons_snap (
    code varchar, asof_date date, fiscal_year integer, item varchar, value double,
    source varchar, source_file varchar, imported_at timestamp,
    primary key (code, asof_date, fiscal_year, item, source));

-- iFinD 拉取记录：哪些 (报告期, 指标) 已经全市场拉过
create table if not exists fetch_log (
    period date, item varchar, source varchar, n_codes integer, cells bigint, fetched_at timestamp,
    primary key (period, item, source));

-- 每次导入/更新一条记录
create table if not exists ingest_log (
    batch_id varchar, kind varchar, detail varchar, rows bigint, status varchar, message varchar,
    logged_at timestamp);
"""

# 主来源优先级：同一 (代码,报告期,指标) 有多个来源时取排序靠前者
SOURCE_RANK = "case source when 'wind' then 1 when 'ifind' then 2 when 'legacy_v2' then 3 else 9 end"

VIEWS = f"""
create or replace view fin_latest as
select code, period, item, value, source from (
  select *, row_number() over (partition by code, period, item order by {SOURCE_RANK}, fetched_at desc) rn
  from fin_fact where value is not null) where rn = 1;

create or replace view mkt_latest as
select m.code, m.item, m.value, m.trade_date from mkt_snap m
join (select item, max(trade_date) as d from mkt_snap group by item) x on m.item = x.item and m.trade_date = x.d;

-- Wind 领先预测 90 天的最新一期快照
create or replace view cons_latest as
select c.* from cons_snap c
join (select max(asof_date) as d from cons_snap where source = 'wind_west90') x on c.asof_date = x.d
where c.source = 'wind_west90';
"""


class Conn:
    """DuckDB 连接的薄包装：兼容新版 DuckDB 的严格模式。

    新版要求“上一条语句的结果必须读完，才能在同一连接上做下一件事”，否则报
    Resource In Use Error。这里在每次 execute / register / unregister / close 之前
    先把上一条结果读空；fetchone() 也改为读完全部结果后取第一行。
    """

    def __init__(self, c):
        self._c = c
        self._in_tx = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()  # 关库时 DuckDB 把 .wal 并回数据库文件

    @contextmanager
    def transaction(self):
        """里面的写入要么全部生效，要么全部撤销。可以套用，只有最外层提交。"""
        if self._in_tx:
            yield self
            return
        self._drain()
        self._c.begin()
        self._in_tx = True
        try:
            yield self
            self._drain()
            self._c.commit()
        except BaseException:
            self._drain()
            self._c.rollback()
            raise
        finally:
            self._in_tx = False

    def _drain(self):
        try:
            self._c.fetchall()
        except Exception:
            pass

    def execute(self, *a, **k):
        self._drain()
        self._c.execute(*a, **k)
        return self

    def fetchone(self):
        rows = self._c.fetchall()
        return rows[0] if rows else None

    def fetchall(self):
        return self._c.fetchall()

    def df(self):
        return self._c.df()

    def register(self, *a, **k):
        self._drain()
        return self._c.register(*a, **k)

    def unregister(self, *a, **k):
        self._drain()
        return self._c.unregister(*a, **k)

    def sql(self, *a, **k):
        self._drain()
        return self._c.sql(*a, **k)

    def close(self):
        self._drain()
        return self._c.close()

    def __getattr__(self, name):
        return getattr(self._c, name)


def connect(read_only: bool = False) -> Conn:
    paths.DATA.mkdir(parents=True, exist_ok=True)
    con = Conn(duckdb.connect(str(paths.DB_FILE), read_only=read_only))
    if not read_only:
        con.execute(SCHEMA)
        con.execute("alter table security add column if not exists active boolean")
        con.execute(VIEWS)
        from . import chip            # 筹码结构表（2026-12-09 加入）
        con.execute(chip.SCHEMA)
    return con


def log(con, kind: str, detail: str, rows: int, status: str = "成功", message: str = "", batch_id: str | None = None):
    con.execute("insert into ingest_log values (?,?,?,?,?,?,?)",
                [batch_id or str(uuid.uuid4())[:8], kind, detail, int(rows or 0), status, message, dt.datetime.now()])


def upsert_df(con, table: str, df, keys: list[str]):
    """用 DataFrame 覆盖写入（按主键先删后插，插不进去时删掉的也撤销）。"""
    if df is None or len(df) == 0:
        return 0
    con.register("_up", df)
    try:
        cond = " and ".join(f"t.{k} = s.{k}" for k in keys)
        cols = ",".join(df.columns)
        with con.transaction():
            con.execute(f"delete from {table} t using _up s where {cond}")
            con.execute(f"insert into {table} ({cols}) select {cols} from _up")
    finally:
        con.unregister("_up")
    return len(df)
