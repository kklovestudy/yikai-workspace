"""筹码结构：A股大市值 + 港股通大市值的股东结构拆解（2026-12-09 加入）。

方法与《神华美的_交易逻辑切换》底稿一致：
- A股端：前十大流通股东逐个按名称归类为 保险 / 公募 / ETF / 外资 / 国家队 / 社保养老 / 私募 / 其他资管 / 员工持股 /
  控股股东·产业·个人；外资里的陆股通用 iFinD“陆股通持股占流通A股比”（全量，不受前十大限制）替换前十大里的香港中央结算。
- H股端：南向港股通持股（港交所披露易，中国结算在中央结算系统内的持股）；A+H 公司统一换算成“占总股本 %”。
- 主导资金 = 保险/公募/ETF/外资/南向 中占总股本最高的一类；边际资金 = 最近一个季度占比变动绝对值最大的一类。

数据来源（全部为 iFinD 数据接口 + 港交所公开数据；日常 Wind 取数表不涉及）：
- iFinD 智能选股（smart_stock_picking）：前十大流通股东明细（名称、持股数、占总股本比例、市值、增减持）、
  陆股通/基金/保险持股比例、总股本、流通A股、H股股本、A股市值池；
- iFinD 基础数据：港股总市值（ths_market_value_hks，港元）、公司中文全称（A/H 配对用）、港股申万一级；
- 港交所披露易“沪港通及深港通持股纪录”：南向持股（只保留近 12 个月，所以每个季度至少更新一次）。

鉴权沿用 ifind_bootstrap.Client（Windows 用户环境变量 ifind_api_refresh_token，或 IFIND_TOKEN_FILE）。
"""
from __future__ import annotations

import datetime as dt
import re
import time

import numpy as np
import pandas as pd

from . import db

ALL_A_BLOCK = "001005010"
HKEX_URL = "https://www3.hkexnews.hk/sdw/search/mutualmarket_c.aspx?t=hk"

SCHEMA = """
create table if not exists chip_universe (
    asof_date date, code varchar, market varchar, name varchar, corp_name varchar, sw_l1 varchar,
    mcap double, mcap_ccy varchar, a_code varchar, hk_code varchar, fetched_at timestamp,
    primary key (asof_date, code));
-- A股前十大流通股东明细（pct_total = 占总股本 %）
create table if not exists chip_holder (
    code varchar, period date, rank integer, holder varchar, holder_type varchar, shares double, pct_total double,
    mv double, status varchar, category varchar, source varchar, fetched_at timestamp,
    primary key (code, period, rank));
-- A股汇总字段：lgt_pct_floatA（陆股通占流通A股%）、fund_pct_float（基金占流通股%）、ins_pct_float（保险占流通股%）、
--             total_shares、float_a_shares、h_shares（股）
create table if not exists chip_agg (
    code varchar, period date, item varchar, value double, source varchar, fetched_at timestamp,
    primary key (code, period, item));
-- 南向港股通持股（港交所披露易）
create table if not exists chip_south (
    hk_code varchar, trade_date date, shares double, pct_issued double, source varchar, fetched_at timestamp,
    primary key (hk_code, trade_date));
-- 公司层面的筹码结构（占总股本 %；A+H 合并），每次更新后重算
create table if not exists chip_struct (
    company varchar, period date, category varchar, pct_total double, src_period date, method varchar,
    primary key (company, period, category));
-- 取数记录：每个报告期拿到多少只、缺多少只（缺的下次更新自动重试）
create table if not exists chip_fetch_log (
    period date, kind varchar, n_target integer, n_got integer, missing varchar, fetched_at timestamp,
    primary key (period, kind));
"""

FUND_CATS = ["保险", "公募", "ETF", "外资", "南向"]      # 参与“主导/边际”判断的资金性质
OTHER_CATS = ["国家队", "社保养老", "私募", "其他资管", "员工持股", "控股股东/产业/个人", "H股其他", "非南向"]

# ------------------------------------------------------------------ 股东分类
INS_KW = ['人寿', '保险', '财险', '产险', '再保险', '健康险', '保险资产', '国寿资产', '泰康资产', '太平资产', '平安资产',
          '平安资管', '新华资产', '人保资产', '太保资产', '太平洋资产', '阳光资产', '阳光资管', '大家资产', '华泰资产',
          '中再资产', '光大永明', '合众资产', '长城财富', '民生通惠', '安邦', '国寿投资', '国寿城市', '国寿资本',
          '泰康人寿', '泰康养老', '泰康保险', '泰康资产', '中保投资', '中国保险投资基金', '保险资管']
INS_PILOT_KW = ['国丰兴华', '鸿鹄志远', '太保致远', '太平卓远', '太平(深圳)私募', '泰康稳行']     # 险资长期股票投资试点
NT_KW = ['中国证券金融', '中央汇金', '汇金资产', '国新投资', '国新宏盛', '国新发展', '诚通金控', '诚通基金', '中国诚通控股']
SSF_KW = ['全国社保基金', '社保基金', '基本养老保险基金', '社会保障基金', '企业年金', '职业年金', '养老金产品']
FOREIGN_CN = ['高瓴', '瑞银集团', '瑞士银行', '摩根大通', '摩根士丹利国际', '高盛', '巴克莱', '花旗', '汇丰银行', '法国巴黎银行',
              '野村', '德意志银行', '新加坡政府投资', '淡马锡', '挪威中央银行', '阿布达比', '科威特政府', '卡塔尔', '加拿大年金',
              '澳门金融管理局', '香港金融管理局', '安联', '富达国际', '贝莱德', '先锋领航', '施罗德投资管理(香港)', '大新银行',
              '东亚银行', '星展银行', '渣打', '-QFII', '(QFII)', '含QFII', 'RQFII', '香港资产管理有限公司-']
FOREIGN_EN = ['UBS', 'MERRILL', 'J.P.', 'J. P.', 'JPMORGAN', 'MORGAN STANLEY', 'GOLDMAN', 'BARCLAYS', 'CITIGROUP', 'CITIBANK',
              'HSBC', 'BNP', 'NOMURA', 'CREDIT SUISSE', 'DEUTSCHE', 'SOCIETE GENERALE', 'GOVERNMENT OF SINGAPORE',
              'GIC PRIVATE', 'TEMASEK', 'NORGES', 'ABU DHABI', 'KUWAIT', 'QATAR', 'CANADA PENSION', 'INVESCO', 'FIDELITY',
              'BLACKROCK', 'VANGUARD', 'SCHRODER', 'ALLIANZ', 'AMUNDI', 'ROBECO', 'WELLINGTON', 'T. ROWE', 'FRANKLIN',
              'ABERDEEN', 'MATTHEWS', 'GATES FOUNDATION', 'MACQUARIE', 'CLSA', 'HILLHOUSE', 'HHLR', 'SECURITIES PLC',
              'SECURITIES (HONG KONG)', 'BANK', 'FUND,', 'FUND ', 'INDEX FUND', 'PENSION', 'INVESTMENT AUTHORITY',
              'ASSET MANAGEMENT']


def classify(name, pct=None) -> str:
    """按股东名称归类。pct = 占总股本 %（保险持股 ≥20% 视为控股股东，如中国平安之于平安银行）。"""
    n = str(name or '').strip()
    u = n.upper()
    if not n:
        return '控股股东/产业/个人'
    if 'HKSCC' in u or '香港中央结算(代理人)' in n or '香港中央结算（代理人）' in n:
        return 'H股代理人'
    if '香港中央结算有限公司' in n:
        return '外资'                     # 陆股通
    if any(k in n for k in ['员工持股', '持股计划', '长期服务计划', '核心人员持股']):
        return '员工持股'
    if any(k in n for k in NT_KW):
        return '国家队'
    if any(k in n for k in SSF_KW):
        return '社保养老'
    if any(k in n for k in INS_PILOT_KW):
        return '保险'
    is_fund = ('证券投资基金' in n or re.search(r'(银行|证券)[^-]*-.*基金$', n)) and '私募' not in n
    if '交易型开放式' in n or re.search(r'ETF', u) or ('指数' in n and '基金' in n and '私募' not in n):
        return '公募' if '联接' in n else 'ETF'
    if is_fund:
        return '公募'                     # 保险系基金公司（泰康基金、国寿安保等）发行的公募基金归公募
    if any(k in n for k in INS_KW) and '英大国际控股' not in n:
        return '控股股东/产业/个人' if (pct is not None and pct >= 20) else '保险'
    if '私募' in n:
        return '私募'
    if any(k in n for k in FOREIGN_CN) or (re.search(r'[A-Z]{3,}', u) and any(k in u for k in FOREIGN_EN)):
        return '外资'
    if any(k in n for k in ['资产管理计划', '资管计划', '资管-', '资产管理产品', '信托计划', '信托有限公司-', '信托-', '理财', '集合资金']):
        return '其他资管'
    return '控股股东/产业/个人'


# ------------------------------------------------------------------ 取数（iFinD 智能选股）
def _clean_cols(x: pd.DataFrame) -> pd.DataFrame:
    x = x.copy()
    x.columns = [c.split('(')[0].split('[')[0] for c in x.columns]
    return x


def _wc(cl, q: str) -> pd.DataFrame | None:
    """智能选股；无数据返回空表，网络/接口异常返回 None（调用方重试）。"""
    from .ifind_bootstrap import IFinDError, IFinDUnreachable
    for i in range(3):
        try:
            d = cl.post("smart_stock_picking", {"searchstring": q, "searchtype": "stock"})
            t = (d.get("tables") or [{}])[0].get("table", {})
            return _clean_cols(pd.DataFrame(t)) if t else pd.DataFrame()
        except IFinDUnreachable:
            return None
        except IFinDError as e:
            if "no data" in str(e).lower() or "-4001" in str(e):
                return pd.DataFrame()
            time.sleep(1.5 * (i + 1))
        except Exception:
            time.sleep(1.5 * (i + 1))
    return None


def _cascade(cl, codes, make_q, sizes=(40, 10, 1), progress=None, failed: set | None = None):
    """按代码分批查询；缺失的代码逐层缩小批量重查（智能选股批量查询偶尔漏股）。

    failed：收集最后一次查询没成功的代码（断网、接口报错），它们不算“没有数据”。
    """
    errored: set = set()
    got, todo = [], list(codes)
    for bs in sizes:
        for i in range(0, len(todo), bs):
            b = todo[i:i + bs]
            x = _wc(cl, make_q(b))
            if x is None:
                errored.update(b)
            else:
                errored.difference_update(b)
            if x is not None and len(x) and "股票代码" in x:
                got.append(x[x["股票代码"].isin(b)])
            time.sleep(0.12)
        have = set(pd.concat(got)["股票代码"]) if got else set()
        todo = [c for c in todo if c not in have]
        if not todo:
            break
        if progress:
            progress(f"      · 补查 {len(todo)} 只")
    if failed is not None:
        failed.update(errored & set(todo))
    return (pd.concat(got, ignore_index=True) if got else pd.DataFrame()), todo


def fetch_a_period(cl, con, period: dt.date, codes: list[str], progress=print) -> dict:
    D = period.strftime("%Y%m%d")
    tail = f" 十大流通股东名称[{D}] 十大流通股东持股比例[{D}] 十大流通股东类型[{D}]"
    bad, bad2 = set(), set()
    h, miss = _cascade(cl, codes, lambda b: " ".join(b) + tail, progress=progress, failed=bad)
    a, miss2 = _cascade(cl, codes, lambda b: " ".join(b) + f" 陆股通持股占流通a股比[{D}] 基金持股占流通股比例[{D}] "
                        f"保险持股占流通股比例[{D}] 总股本[{D}] 流通A股[{D}] 香港上市股[{D}]", sizes=(100, 25, 5), failed=bad2)
    if bad or bad2:
        progress(f"   ⚠ {period} 有 {len(bad | bad2)} 只没查成，下次再查")
    # 没查成的不记进缺失清单：记了以后，旧报告期就再也不查它们
    return save_a_period(con, period, codes, h, miss, a, miss2, failed=bad, failed2=bad2)


def save_a_period(con, period, codes, h, miss, a, miss2, failed=(), failed2=()) -> dict:
    now = dt.datetime.now()
    if len(h):
        h = h.rename(columns={"股票代码": "code", "流通股东排名": "rank", "流通股东名称": "holder", "流通股东类型": "holder_type",
                              "流通股东持股数量": "shares", "流通股东持股比例": "pct_total", "流通股东持股市值": "mv",
                              "流通股东持股状态": "status"})
        h["rank"] = pd.to_numeric(h["rank"], errors="coerce")  # 缺的位置 iFinD 给 "-"
        h = h.dropna(subset=["rank", "holder"])
        h["rank"] = h["rank"].astype(int)
        h = h.drop_duplicates(["code", "rank"])
        h["category"] = [classify(n, p) for n, p in zip(h["holder"], pd.to_numeric(h["pct_total"], errors="coerce"))]
        h = h.assign(period=period, source="ifind_wc", fetched_at=now)[
            ["code", "period", "rank", "holder", "holder_type", "shares", "pct_total", "mv", "status", "category",
             "source", "fetched_at"]]
        for c in ("shares", "pct_total", "mv"):
            h[c] = pd.to_numeric(h[c], errors="coerce")
        if len(h):
            with con.transaction():
                con.execute("delete from chip_holder where period=? and code in (select unnest(?))", [period, h["code"].unique().tolist()])
                db.upsert_df(con, "chip_holder", h, ["code", "period", "rank"])
    _log_fetch(con, period, "holder", codes, miss, failed, now)
    n_agg = 0
    if len(a):
        ren = {"陆股通持股占流通a股比": "lgt_pct_floatA", "基金持股占流通股比例": "fund_pct_float",
               "保险持股占流通股比例": "ins_pct_float", "总股本": "total_shares", "流通a股": "float_a_shares",
               "香港上市股": "h_shares"}
        a = a.rename(columns={"股票代码": "code"})
        cols = [c for c in ren if c in a.columns]
        lg = a[["code"] + cols].melt(id_vars="code", var_name="item", value_name="value")
        lg["item"] = lg["item"].map(ren)
        lg["value"] = pd.to_numeric(lg["value"], errors="coerce")
        lg = lg.dropna(subset=["value"]).drop_duplicates(["code", "item"])
        lg = lg.assign(period=period, source="ifind_wc", fetched_at=now)[["code", "period", "item", "value", "source", "fetched_at"]]
        n_agg = db.upsert_df(con, "chip_agg", lg, ["code", "period", "item"])
    _log_fetch(con, period, "agg", codes, miss2, failed2, now)
    return {"明细": int(h["code"].nunique()) if len(h) else 0, "缺明细": len(miss), "汇总行": n_agg}


def _log_fetch(con, period, kind: str, codes, miss, failed, now):
    """缺失清单只记查到了、确实没有数据的；这次没查或没查成的，原来怎么记还怎么记。

    n_target、n_got 是这一次的。
    """
    old = con.execute("select missing from chip_fetch_log where period=? and kind=?", [period, kind]).fetchone()
    keep = set(((old and old[0]) or "").split(",")) - (set(codes) - set(failed)) - {""}
    con.execute("insert or replace into chip_fetch_log values (?,?,?,?,?,?)",
                [period, kind, len(codes), len(codes) - len(miss), ",".join(sorted(keep | (set(miss) - set(failed)))), now])


# ------------------------------------------------------------------ 标的池
def latest_trade_date(cl, today: dt.date | None = None) -> dt.date:
    today = today or dt.date.today()
    d = cl.post("get_trade_dates", {"marketcode": "212001", "startdate": (today - dt.timedelta(days=15)).isoformat(),
                                    "enddate": today.isoformat(),
                                    "functionpara": {"mode": "1", "dateType": "0", "period": "D", "periodnum": "-1",
                                                     "dateFormat": "0"}})
    ds = [dt.date.fromisoformat(x) for x in (d.get("tables") or {}).get("time") or []]
    ds = [x for x in ds if x < today] or ds          # 当天未收盘时用上一交易日
    return max(ds)


def build_universe(cl, con, p, hk_rows: pd.DataFrame | None, progress=print) -> pd.DataFrame:
    asof = latest_trade_date(cl)
    D = asof.strftime("%Y%m%d")
    a_min, h_min = float(p.get("chip_a_mv_min", 200)), float(p.get("chip_h_mv_min", 200))
    progress(f"  · A股市值池（{asof}，≥{a_min:.0f} 亿元）")
    x = _wc(cl, f"总市值[{D}]大于{a_min:g}亿")
    if x is None or not len(x):
        raise RuntimeError("iFinD 没有返回 A 股市值池，稍后再试")
    ua = x.rename(columns={"股票代码": "code", "股票简称": "name", "总市值": "mcap"})[["code", "name", "mcap"]]
    ua = ua[~ua["code"].str.endswith(".BJ")].assign(mcap=lambda d: pd.to_numeric(d["mcap"], errors="coerce"))
    # 全A公司全称（AH 配对）
    d = cl.post("data_pool", {"reportname": "p03291", "functionpara": {"date": D, "blockname": ALL_A_BLOCK,
                                                                       "iv_type": "allcontract"},
                              "outputpara": "p03291_f002,p03291_f004"})
    t = d["tables"][0]["table"]
    alla = pd.DataFrame({"code": t["p03291_f002"], "name": t["p03291_f004"]})
    alla = alla[~alla["code"].str.endswith(".BJ")]
    cn = cl.basic(alla["code"].tolist(), [{"indicator": "ths_corp_cn_name_stock", "indiparams": []},
                                           {"indicator": "ths_the_sw_industry_stock", "indiparams": ["1", asof.isoformat()]}])
    alla = alla.merge(cn.rename(columns={"ths_corp_cn_name_stock": "corp_name", "ths_the_sw_industry_stock": "sw_l1"}),
                      on="code", how="left")
    ua = ua.merge(alla[["code", "corp_name", "sw_l1"]], on="code", how="left")
    ua["market"], ua["mcap_ccy"] = "A", "CNY"
    # 港股通：港交所南向名单 → iFinD 港元总市值
    uh = pd.DataFrame()
    if hk_rows is not None and len(hk_rows):
        hk_codes = sorted(hk_rows["hk_code"].unique())
        progress(f"  · 港股通市值（{len(hk_codes)} 只，≥{h_min:.0f} 亿港元）")
        w = cl.basic(hk_codes, [{"indicator": "ths_market_value_hks", "indiparams": [asof.isoformat(), "HKD"]},
                                {"indicator": "ths_stock_short_name_hks", "indiparams": []},
                                {"indicator": "ths_corp_cn_name_hks", "indiparams": []},
                                {"indicator": "ths_the_sw_industry_hks", "indiparams": ["1", asof.isoformat()]}])
        w = w.rename(columns={"ths_market_value_hks": "mcap", "ths_stock_short_name_hks": "name",
                              "ths_corp_cn_name_hks": "corp_name", "ths_the_sw_industry_hks": "sw_l1"})
        w["mcap"] = pd.to_numeric(w["mcap"], errors="coerce")
        uh = w[w["mcap"] > h_min * 1e8].copy()
        uh["market"], uh["mcap_ccy"] = "HK", "HKD"
    # AH 配对（公司中文全称完全一致）
    amap = alla.dropna(subset=["corp_name"]).drop_duplicates("corp_name").set_index("corp_name")["code"]
    if len(uh):
        uh["a_code"] = uh["corp_name"].map(amap)
        uh["hk_code"] = uh["code"]
        hmap = uh.dropna(subset=["a_code"]).set_index("a_code")["code"]
        ua["hk_code"] = ua["code"].map(hmap)
    else:
        ua["hk_code"] = None
    ua["a_code"] = ua["code"]
    if len(uh):   # A+H 公司但 A 股市值低于门槛：仍以 A 代码建公司行（市值取港元口径），保证 A、H 两端合并
        extra = uh[uh["a_code"].notna() & ~uh["a_code"].isin(ua["code"])].copy()
        if len(extra):
            nm = alla.set_index("code")
            extra = pd.DataFrame({"code": extra["a_code"], "name": extra["a_code"].map(nm["name"]),
                                  "corp_name": extra["corp_name"], "sw_l1": extra["a_code"].map(nm["sw_l1"]),
                                  "mcap": extra["mcap"], "market": "A", "mcap_ccy": "HKD", "a_code": extra["a_code"],
                                  "hk_code": extra["code"]})
            ua = pd.concat([ua, extra], ignore_index=True)
    u = pd.concat([ua, uh], ignore_index=True)
    u = u.assign(asof_date=asof, fetched_at=dt.datetime.now())[
        ["asof_date", "code", "market", "name", "corp_name", "sw_l1", "mcap", "mcap_ccy", "a_code", "hk_code", "fetched_at"]]
    old = con.execute("select count(*) from chip_universe where asof_date=(select max(asof_date) from chip_universe)").fetchone()[0]
    if len(u) < old * 0.7:  # 多半是接口只返回了一部分；存下去，少掉的公司会从结果里消失
        raise RuntimeError(f"标的池只有 {len(u)} 只，上次有 {old} 只，没有更新。确认是自己调高了市值下限，再把下限分几次调")
    with con.transaction():
        con.execute("delete from chip_universe where asof_date=?", [asof])
        db.upsert_df(con, "chip_universe", u, ["asof_date", "code"])
    return u


# ------------------------------------------------------------------ 港交所南向持股
def _cell(text: str) -> float | None:
    try:
        return float(text.replace(",", "").replace("%", ""))
    except ValueError:  # "-"、空白
        return None


def hkex_southbound(date: dt.date, session=None) -> pd.DataFrame:
    """港交所披露易：沪港通及深港通持股纪录（南向，港股）。只保留近 12 个月。"""
    import requests
    from html.parser import HTMLParser
    s = session or requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0"})
    html0 = s.get(HKEX_URL, timeout=60).text
    fields = {}
    for name in ["__EVENTTARGET", "__EVENTARGUMENT", "__VIEWSTATE", "__VIEWSTATEGENERATOR", "today", "sortBy",
                 "sortDirection", "originalShareholdingDate", "alertMsg"]:
        m = re.search(r'name="%s"[^>]*value="([^"]*)"' % re.escape(name), html0) or \
            re.search(r'value="([^"]*)"[^>]*name="%s"' % re.escape(name), html0)
        fields[name] = m.group(1) if m else ""
    fields["txtShareholdingDate"] = date.strftime("%Y/%m/%d")
    fields["btnSearch"] = "搜尋"
    html = s.post(HKEX_URL, data=fields, timeout=120).text

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.rows, self.row, self.cell, self.in_td, self.in_body = [], None, "", False, False

        def handle_starttag(self, tag, attrs):
            if tag == "tbody":
                self.in_body = True
            elif tag == "tr" and self.in_body:
                self.row = []
            elif tag == "td" and self.row is not None:
                self.in_td, self.cell = True, ""

        def handle_endtag(self, tag):
            if tag == "td" and self.in_td:
                self.row.append(self.cell.strip())
                self.in_td = False
            elif tag == "tr" and self.row is not None:
                self.rows.append(self.row)
                self.row = None
            elif tag == "tbody":
                self.in_body = False

        def handle_data(self, data):
            if self.in_td:
                self.cell += data

    pz = P()
    pz.feed(html)
    shown = (re.search(r'name="txtShareholdingDate"[^>]*value="(\d{4}/\d{2}/\d{2})"', html)
             or re.search(r"持股日期[:：]\s*(\d{4}/\d{2}/\d{2})", re.sub(r"<[^>]+>", " ", html)))
    out = []
    for r in pz.rows:
        if len(r) < 4:
            continue
        v = [re.sub(r"^[^:：]*[:：]\s*", "", x).strip() for x in r]
        if not v[0].isdigit():
            continue
        shares, pct = _cell(v[2]), _cell(v[3])
        if shares is None and pct is None:
            continue
        out.append({"hk_code": f"{int(v[0]):04d}.HK", "name": v[1], "shares": shares, "pct_issued": pct})
    df = pd.DataFrame(out)
    df["trade_date"] = dt.datetime.strptime(shown.group(1), "%Y/%m/%d").date() if shown else date
    return df


def save_south(con, df: pd.DataFrame, source="hkex"):
    if df is None or not len(df):
        return 0
    x = df.assign(source=source, fetched_at=dt.datetime.now())[["hk_code", "trade_date", "shares", "pct_issued", "source",
                                                                 "fetched_at"]]
    return db.upsert_df(con, "chip_south", x, ["hk_code", "trade_date"])


# ------------------------------------------------------------------ 计算：公司层面筹码结构
def quarter_ends(start: dt.date, end: dt.date) -> list[dt.date]:
    out = []
    for y in range(start.year, end.year + 1):
        for m, d in ((3, 31), (6, 30), (9, 30), (12, 31)):
            q = dt.date(y, m, d)
            if start <= q <= end:
                out.append(q)
    return out


def rebuild_struct(con) -> int:
    """由 chip_holder / chip_agg / chip_south / chip_universe 重算 chip_struct（占总股本 %）。"""
    u = con.execute("select * from chip_universe where asof_date=(select max(asof_date) from chip_universe)").df()
    if not len(u):
        return 0
    h = con.execute("select code, period, category, pct_total, holder from chip_holder").df()
    ag = con.execute("select code, period, item, value from chip_agg").df()
    sb = con.execute("select hk_code, trade_date, shares, pct_issued from chip_south order by hk_code, trade_date").df()
    agw = ag.pivot_table(index=["code", "period"], columns="item", values="value", aggfunc="last") if len(ag) else pd.DataFrame()
    rows = []
    # --- A股端
    if len(h):
        h = h[h["category"] != "H股代理人"].copy()
        lgt = h["holder"].str.contains("香港中央结算有限公司", na=False)
        cat = h.groupby(["code", "period", "category"])["pct_total"].sum().reset_index()
        hk_lgt = h[lgt].groupby(["code", "period"])["pct_total"].sum()
        for (code, period), g in cat.groupby(["code", "period"]):
            vals = dict(zip(g["category"], g["pct_total"]))
            meth = {}
            # 外资：陆股通用全量口径替换前十大里的香港中央结算
            lg_full = None
            if len(agw) and (code, period) in agw.index:
                r = agw.loc[(code, period)]
                if pd.notna(r.get("lgt_pct_floatA")) and pd.notna(r.get("float_a_shares")) and pd.notna(r.get("total_shares")) \
                        and r.get("total_shares"):
                    lg_full = r["lgt_pct_floatA"] * r["float_a_shares"] / r["total_shares"]
            if lg_full is not None:
                vals["外资"] = vals.get("外资", 0) - hk_lgt.get((code, period), 0) + lg_full
                meth["外资"] = "前十大(除陆股通)+陆股通全量"
            for c, v in vals.items():
                rows.append((code, period, c, v, period, meth.get(c, "A股前十大流通股东")))
            for c in ["保险", "公募", "ETF", "外资"]:
                if c not in vals:
                    rows.append((code, period, c, 0.0, period, "A股前十大流通股东（未上榜记0）"))
    # --- H股端（南向）：映射到季末
    if len(sb):
        sb["trade_date"] = pd.to_datetime(sb["trade_date"]).dt.date
        tot = agw["total_shares"] if len(agw) and "total_shares" in agw else pd.Series(dtype=float)
        hsh = agw["h_shares"] if len(agw) and "h_shares" in agw else pd.Series(dtype=float)
        for _, r in u.iterrows():
            hk = r["hk_code"] if r["market"] == "A" else (r["code"] if r["market"] == "HK" else None)
            if not hk or pd.isna(hk):
                continue
            if r["market"] == "HK" and pd.notna(r.get("a_code")):
                continue                          # A+H 公司在 A 股那一行统一处理
            s = sb[sb["hk_code"] == hk]
            if not len(s):
                continue
            for _, x in s.iterrows():
                d = x["trade_date"]
                qe = _qend(d)
                if qe is None:
                    continue
                if r["market"] == "A":            # A+H：南向股数 ÷ 总股本
                    code = r["code"]
                    ts = _asof_val(tot, code, qe)
                    hs = _asof_val(hsh, code, qe)
                    if not ts or pd.isna(x["shares"]):
                        continue
                    rows.append((code, qe, "南向", x["shares"] / ts * 100, d, "港交所南向÷总股本"))
                    if hs:
                        rows.append((code, qe, "H股其他", max(hs - x["shares"], 0) / ts * 100, d, "H股股本−南向（外资/港资为主）"))
                else:                             # 纯港股：占已发行股份
                    if pd.isna(x["pct_issued"]):
                        continue
                    rows.append((r["code"], qe, "南向", float(x["pct_issued"]), d, "港交所南向÷已发行股份"))
                    rows.append((r["code"], qe, "非南向", 100 - float(x["pct_issued"]), d, "100%−南向（含大股东、外资、港资）"))
    st = pd.DataFrame(rows, columns=["company", "period", "category", "pct_total", "src_period", "method"])
    st = st.drop_duplicates(["company", "period", "category"], keep="last")
    with con.transaction():
        con.execute("delete from chip_struct")
        return db.upsert_df(con, "chip_struct", st, ["company", "period", "category"])


def _qend(d: dt.date):
    """南向持股日期 → 所属季末（只认季末±7天的快照；其余日期（如最新一天）不进季度结构）。"""
    for m, dd in ((3, 31), (6, 30), (9, 30), (12, 31)):
        q = dt.date(d.year, m, dd)
        if abs((d - q).days) <= 7:
            return q
    return None


def _asof_val(series: pd.Series, code, q):
    if series is None or not len(series):
        return None
    try:
        s = series.xs(code, level=0).dropna()
    except KeyError:
        return None
    s.index = pd.to_datetime(s.index)
    s = s[s.index <= pd.Timestamp(q)]
    return float(s.iloc[-1]) if len(s) else None


# ------------------------------------------------------------------ 主导 / 边际
def summary(con, p) -> dict:
    """返回 {'overview': 每家公司一行, 'series': 公司×季度×类别, 'holders': 最新前十大, 'south': 南向序列}"""
    try:
        u = con.execute("select * from chip_universe where asof_date=(select max(asof_date) from chip_universe)").df()
    except Exception:
        u = pd.DataFrame()
    if not len(u):
        return {"ok": False, "msg": "尚未建立筹码结构数据：在“财务筛选 → 筹码结构”点“更新筹码数据”"}
    st = con.execute("select * from chip_struct").df()
    st["period"] = pd.to_datetime(st["period"])
    dom_min = float(p.get("chip_dom_min", 0.5))
    mar_min = float(p.get("chip_marg_min", 0.3))
    hk_dom = float(p.get("chip_hk_south_dom", 25))
    comp = u[(u["market"] == "A") | u["a_code"].isna()].copy()          # 公司层面：A/AH 用 A 代码，纯港股用港股代码
    comp["类型"] = np.where(comp["market"] == "HK", "港股", np.where(comp["hk_code"].notna(), "A+H", "A股"))
    out = []
    for _, r in comp.iterrows():
        s = st[st["company"] == r["code"]]
        row = {"code": r["code"], "name": r["name"], "类型": r["类型"], "sw_l1": r["sw_l1"],
               "mcap_yi": r["mcap"] / 1e8 if pd.notna(r["mcap"]) else None, "币种": r["mcap_ccy"],
               "hk_code": r["hk_code"] if r["market"] == "A" else r["code"]}
        cur, chg, per = {}, {}, {}
        for c in FUND_CATS + OTHER_CATS:
            sc = s[s["category"] == c].sort_values("period")
            if not len(sc) or pd.isna(sc["pct_total"].iloc[-1]):
                continue
            cur[c] = sc["pct_total"].iloc[-1]
            per[c] = sc["period"].iloc[-1].date()
            if len(sc) >= 2:
                prev_q = _prev_q(per[c])
                pv = sc[sc["period"] == pd.Timestamp(prev_q)]
                if len(pv) and pd.notna(pv["pct_total"].iloc[0]):
                    chg[c] = cur[c] - pv["pct_total"].iloc[0]
        for c in FUND_CATS + OTHER_CATS:
            row[c] = cur.get(c)
            row["Δ" + c] = chg.get(c)
        row["A股报告期"] = per.get("保险") or per.get("外资")
        row["南向季末"] = per.get("南向")
        fc = {c: v for c, v in cur.items() if c in FUND_CATS and v is not None}
        if r["类型"] == "港股":
            sv = cur.get("南向")
            row["主导资金"] = ("南向" if sv >= hk_dom else "境外/港资（推定）") if sv is not None else ""
            row["主导占比"] = sv
        elif fc:
            k = max(fc, key=fc.get)
            row["主导资金"] = k if fc[k] >= dom_min else "无明显机构主导"
            row["主导占比"] = fc[k]
            srt = sorted(fc.items(), key=lambda kv: -kv[1])
            row["第二大"] = f"{srt[1][0]} {srt[1][1]:.1f}%" if len(srt) > 1 and srt[1][1] > 0 else ""
        if not cur:
            row["主导资金"] = "无前十大数据"
        mc = {c: v for c, v in chg.items() if c in FUND_CATS and v is not None}
        if mc:
            k = max(mc, key=lambda c: abs(mc[c]))
            if abs(mc[k]) >= mar_min:
                row["边际资金"] = k
                row["边际方向"] = "增持" if mc[k] > 0 else "减持"
                row["边际变动"] = mc[k]
                rest = sorted([(c, v) for c, v in mc.items() if c != k and abs(v) >= mar_min], key=lambda kv: -abs(kv[1]))
                row["其他明显变动"] = "；".join(f"{c}{'+' if v > 0 else ''}{v:.2f}" for c, v in rest)
            else:
                row["边际资金"] = "无明显变动"
                row["边际变动"] = mc[k]
        out.append(row)
    ov = pd.DataFrame(out)
    for c in ("主导资金", "主导占比", "第二大", "边际资金", "边际方向", "边际变动", "其他明显变动"):
        if c not in ov:  # 全库都没有某一项时（还没取到前十大、只有一个季度），读取方照样按列名取
            ov[c] = None
    holders = con.execute("""select h.* from chip_holder h join (select code, max(period) p from chip_holder group by code) x
                             on h.code=x.code and h.period=x.p order by h.code, h.rank""").df()
    south = con.execute("select * from chip_south order by hk_code, trade_date").df()
    return {"ok": True, "overview": ov, "series": st, "holders": holders, "south": south, "universe": u,
            "asof": u["asof_date"].max(), "params": {"dom_min": dom_min, "mar_min": mar_min, "hk_dom": hk_dom}}


def _prev_q(q: dt.date) -> dt.date:
    m = {3: (q.year - 1, 12, 31), 6: (q.year, 3, 31), 9: (q.year, 6, 30), 12: (q.year, 9, 30)}[q.month]
    return dt.date(*m)


# ------------------------------------------------------------------ 更新入口（筹码结构页“更新筹码数据”）
def update(con, p, progress=print, periods: int | None = None, deadline: float | None = None) -> dict:
    """iFinD + 港交所：刷新标的池，补齐近 N 个季度的前十大流通股东与汇总字段，抓南向持股，重算结构。可重复运行。

    deadline：过了这个时刻不再取下一个报告期，已经取到的照样算进结构。
    """
    import requests
    from .ifind_bootstrap import Client
    from .wind import _latest_report_period
    con.execute(SCHEMA)
    cl = Client()
    today = dt.date.today()
    n_q = int(periods or p.get("chip_quarters", 20))
    # 1) 南向：近 12 个月各季末 + 最新一日
    progress("① 港交所南向持股 …")
    sess = requests.Session()
    have = {r[0] for r in con.execute("select distinct trade_date from chip_south").fetchall()}
    # 季末是周末或假日时，港交所给的是前一交易日，光看 chip_south 认不出已经取过
    fetched = {r[0] for r in con.execute("select period from chip_fetch_log where kind='south'").fetchall()}
    dates = [q for q in quarter_ends(today - dt.timedelta(days=362), today) if q not in have | fetched] + [today]
    latest_df = None
    for d in dates:
        try:
            df = hkex_southbound(d, sess)
            n = save_south(con, df)
            if not n:
                raise RuntimeError("港交所没有返回数据")
            shown = df["trade_date"].iloc[0]
            # 过了几天、给的又确实是季末前后的日子，才记成取过
            if d != today and (today - d).days >= 3 and 0 <= (d - shown).days <= 10:
                con.execute("insert or replace into chip_fetch_log values (?,?,?,?,?,?)",
                            [d, "south", n, n, "", dt.datetime.now()])
            progress(f"   {df['trade_date'].iloc[0] if len(df) else d}：{n} 只")
            if d == today:
                latest_df = df
        except Exception as e:
            progress(f"   ⚠ {d} 南向取数失败：{e}")
    if latest_df is None or not len(latest_df):
        latest_df = con.execute("select hk_code from chip_south where trade_date=(select max(trade_date) from chip_south)").df()
    # 2) 标的池
    progress("② 标的池 …")
    u = build_universe(cl, con, p, latest_df, progress)
    a_codes = sorted(set(u.loc[u["market"] == "A", "code"]) | set(u.loc[u["market"] == "HK", "a_code"].dropna()))
    progress(f"   A股 {int((u['market'] == 'A').sum())} 只（含 A+H {int(u.loc[u['market'] == 'A', 'hk_code'].notna().sum())}）；"
             f"港股通 {int((u['market'] == 'HK').sum())} 只")
    # 3) A股前十大流通股东：近 N 个报告期；已拉过且无缺失的跳过，有缺失的只补缺失
    last = _latest_report_period(today)
    qs = quarter_ends(dt.date(last.year - (n_q // 4) - 1, 1, 1), last)[-n_q:]
    stats, late = {}, 0
    recent = set(qs[-2:])                # 最近两个报告期：缺失的每次更新都重试（iFinD 季报明细常常滞后补齐）
    logged = {r[0] for r in con.execute("select period from chip_fetch_log where kind='holder'").fetchall()}
    for q in reversed(qs):
        done = set(con.execute("select code from chip_holder where period=? group by code", [q]).df()["code"])
        need = [c for c in a_codes if c not in done]
        if q not in recent and q in logged:
            tried = set(con.execute("select code from chip_holder where period=? group by code", [q]).df()["code"])
            miss_old = set((con.execute("select missing from chip_fetch_log where period=? and kind='holder'", [q]).fetchone()
                            or [""])[0].split(","))
            need = [c for c in need if c not in miss_old and c not in tried]     # 只补新进入标的池的股票
        if not need:
            continue
        if deadline and time.time() > deadline:  # 不在一个报告期中途停：没查到的会被记成缺失
            late += 1
            continue
        progress(f"③ {q} 前十大流通股东：{len(need)} 只")
        stats[str(q)] = fetch_a_period(cl, con, q, need, progress)
        progress(f"   {stats[str(q)]}")
        if len(need) >= 100 and not stats[str(q)]["明细"]:
            raise RuntimeError(f"iFinD 没有返回 {q} 的前十大流通股东，稍后再试")
    if late:
        progress(f"   ⚠ 到时间了，还有 {late} 个报告期没取，再点一次接着补")
    progress("④ 重算筹码结构 …")
    n = rebuild_struct(con)
    db.log(con, "筹码结构", f"{qs[0]}~{qs[-1]}", n, message=str(stats)[:500])
    return {"标的池": len(u), "结构行数": n, "报告期": stats}
