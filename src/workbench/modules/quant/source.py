"""量化策略的取数：只读登记的 finance.duckdb，加上工作区里的补充数据。缺了要用的数就抛 DataMissing，不拿旧数顶替。"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

from workbench.modules.quant import cadence

YI = 1e8
MIN_COVER = 0.9  # 行情、当期财报至少覆盖在市股票的这个比例，否则多半是只刷新了一部分
REPORT_ITEMS = {"net_profit_parent": "归母净利", "equity_parent": "归母净资产", "operating_cash_flow": "经营现金流",
                "revenue": "营收", "capex": "资本开支"}  # 两套规则要用的财报科目


class DataMissing(Exception):
    """要用的数据缺了或不完整。任务把它转成阻断，旧名单不变。"""

    def __init__(self, message: str, details: list[str] | None = None) -> None:
        super().__init__(message)
        self.details = details or []


@contextmanager
def connect(path: Path | None) -> Iterator:
    import duckdb

    if not path or not path.is_file():
        raise DataMissing("本机没有登记财务数据库，或文件不存在")
    try:
        con = duckdb.connect(str(path), read_only=True)
    except duckdb.Error as e:
        raise DataMissing("财务数据库打不开，可能正在更新，等更新完再算", [str(e)[:200]]) from e
    try:
        yield con
    except duckdb.Error as e:
        raise DataMissing("财务数据库的表和约定不一致，读不出来", [str(e)[:200]]) from e
    finally:
        con.close()


def latest_day(con, item: str) -> dt.date:
    d = con.execute("select max(trade_date) from mkt_snap where item = ? and value is not null", [item]).fetchone()[0]
    if d is None:
        raise DataMissing(f"财务数据库里没有行情（{item}），先更新财务数据")
    return d


def snapshot(con, date: dt.date, need: list[str], optional: list[str] | None = None) -> pd.DataFrame:
    """在市股票某一天的行情，每项一列；同一项有多个来源时用 Wind 的。optional 里的可以没有。"""
    items = [*need, *(optional or [])]
    m = con.execute(
        "select code, item, value from mkt_snap where trade_date = ? and value is not null and item in (select unnest(?)) "
        "qualify row_number() over (partition by code, item order by case source when 'wind' then 1 else 2 end) = 1",
        [date, items]).df().pivot(index="code", columns="item", values="value").reindex(columns=items)
    s = con.execute("select code, name, sw_l1, list_date, is_st from security where active").df().set_index("code")
    for k in need:
        n = int(m[k].reindex(s.index).notna().sum())
        if n < MIN_COVER * len(s):
            raise DataMissing(f"{date} 的行情不完整：{k} 只有 {n} 只，在市 {len(s)} 只。先把取数表刷新完整再更新财务数据")
    d = s.join(m, how="inner")
    d["list_date"] = pd.to_datetime(d["list_date"])
    d["is_st"] = d["is_st"].astype("boolean").fillna(False).astype(int)
    d["sw_l1"] = d["sw_l1"].fillna("").replace("", "未分类")
    return d


def facts(con, items: list[str], since: dt.date | None = None) -> pd.DataFrame:
    """财务事实，index 为（code, period），每个科目一列，金额是亿元。"""
    f = con.execute("select code, period, item, value from fin_latest where item in (select unnest(?)) and period >= ?",
                    [items, since or dt.date(1990, 1, 1)]).df()
    f["period"] = pd.to_datetime(f["period"])
    return f.pivot(index=["code", "period"], columns="item", values="value").reindex(columns=items)


def deadline(p: pd.Timestamp) -> pd.Timestamp:
    """定期报告的法定披露截止日。库里没有实际披露日，用它代替：只会晚用，不会提前用到。"""
    y = p.year
    return {3: pd.Timestamp(y, 4, 30), 6: pd.Timestamp(y, 8, 31), 9: pd.Timestamp(y, 10, 31),
            12: pd.Timestamp(y + 1, 4, 30)}[p.month]


def published(period: pd.Series, date: dt.date) -> pd.Series:
    """披露日。库里已有的财报就是已经披露的，所以不晚于行情日：月末最后一个交易日常早于截止日，不这样会漏掉当期财报。"""
    return period.map(deadline).clip(upper=pd.Timestamp(date))


def quarter_text(k: int) -> str:
    return f"{k // 4}Q{k % 4 + 1}"


def due_quarter(date: dt.date) -> int:
    """到 date 为止，应当已披露到哪个季度（年 × 4 + 0～3）。

    披露截止日是 4、8、10 月底。月底逢周末时，当月最后一个交易日就按已到截止日算，因为正式调仓就在这一天；
    截止日之前不要求当期财报，例如 4 月中旬只要求上年三季报。"""
    done = [k for m, k in ((4, 0), (8, 1), (10, 2)) if date >= cadence.planned(date.year, m)]
    return date.year * 4 + (done[-1] if done else -2)


def check_reports(con, date: dt.date) -> None:
    """正式调仓要用当期财报；4 月底还要用到年报。库里没有就停下，免得拿旧财报调了仓。"""
    k = due_quarter(date)
    need = [k] + ([k - 1] if k % 4 == 0 else [])
    total = con.execute("select count(*) from security where active").fetchone()[0]
    if not total:
        raise DataMissing("财务数据库里没有在市股票，先更新财务数据")
    for q in need:
        end = (pd.Timestamp(q // 4, q % 4 * 3 + 3, 1) + pd.offsets.MonthEnd(0)).date()
        n = dict(con.execute(
            "select f.item, count(distinct f.code) from fin_latest f join security s on s.code = f.code and s.active "
            "where f.period = ? and f.value is not null and f.item in (select unnest(?)) group by f.item",
            [end, list(REPORT_ITEMS)]).fetchall())
        if short := {name: n.get(k, 0) for k, name in REPORT_ITEMS.items() if n.get(k, 0) < MIN_COVER * total}:
            raise DataMissing(f"该正式调仓了，但 {quarter_text(q)} 财报只有 {min(short.values())} 只"
                              f"（不够的科目：{'、'.join(short)}），在市 {total} 只。"
                              f"先把取数表的报告期改成 {end} 刷新，更新财务数据后再算")


def read_extra(path: Path, need: list[str]) -> pd.DataFrame:
    try:
        d = pd.read_csv(path, dtype={"code": str, "period": str}, encoding="utf-8-sig")
    except (OSError, ValueError) as e:
        raise DataMissing(f"补充数据 {path.name} 读不出来", [str(e)[:200]]) from e
    if not set(need) <= set(d.columns):
        raise DataMissing(f"补充数据 {path.name} 应有列：{'、'.join(need)}")
    if "code" in d.columns:  # 带空格或小写的代码对不上行情，会让该剔除的公司漏掉
        d["code"] = d["code"].map(lambda c: c.strip().upper() if isinstance(c, str) else c)
    if "period" in need:
        d["period"] = pd.to_datetime(d["period"])
    return d


def dated(folder: Path, name: str, upto: dt.date | None = None) -> list[tuple[dt.date, Path]]:
    """补充数据里的 <name>_YYYYMMDD.csv，按日期从旧到新。"""
    out = []
    for p in folder.glob(f"{name}_????????.csv"):
        try:
            d = dt.datetime.strptime(p.stem.rsplit("_", 1)[1], "%Y%m%d").date()
        except ValueError:
            continue
        if upto is None or d <= upto:
            out.append((d, p))
    return sorted(out)
