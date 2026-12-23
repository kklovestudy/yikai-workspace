"""公网行情与汇率接口（技术设计 6.5）。每个来源的解析器各自独立，接口改版时单独修。

接口形态 2026-12-21 在主力机上实测，原文样本在 tests/fixtures/mkt/：

- 日线（开高低收、成交量，不复权）：东方财富 push2his kline → 腾讯 fqkline → 新浪 getKLineData（只 A 股），
  按顺序自动换源，每条记录带来源；
- 当日估值：PE-TTM、PB-MRQ 锁定东方财富 ulist（f115、f23）为主源；主源失败时用腾讯实时行情
  （第 39 位 PE-TTM、第 46 位 PB，港股只有 PE），记为换源（primary = False），不进同一条序列、不参与分位；
- 除权事件：东方财富数据中心的 A 股分红送转、A 股配股、港股分红送转三张表（2026-12-22 实测），用来折算目标价，见 corp.py；
- 汇率：中国外汇交易中心人民币汇率中间价（可回补历史）为主源；当天取不到时用新浪即期价兜底并打标。

成交量统一为“股”（东方财富、腾讯的 A 股是“手”，×100）；金额为元，取不到时为空。
公网请求只发证券代码，不带任何个人信息。
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from workbench.modules.mkt.codes import Sec, normalize

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
TIMEOUT = 12


class SourceError(Exception):
    pass


@dataclass
class Bar:
    code: str
    date: str
    open: float | None
    high: float | None
    low: float | None
    close: float
    volume: float | None
    amount: float | None
    source: str


@dataclass
class Snap:
    code: str
    date: str  # 行情时间所在日期
    price: float | None
    prev_close: float | None
    pe_ttm: float | None
    pb_mrq: float | None
    mcap: float | None  # 亿元，报价币种
    source: str
    primary: bool


@dataclass
class FxPoint:
    pair: str  # HKD/CNY、USD/CNY
    date: str
    rate: float
    source: str
    kind: str  # 中间价 / 即期


@dataclass
class CorpAction:
    code: str
    ex_date: str
    kind: str  # 分红送转 / 配股
    share_ratio: float | None  # 每 1 股新增几股；只派现金为 0；方案文字读不懂为 None
    cash: float | None  # A 股每股税前派现（元）；港股币种不一，只留在 text 里
    rights_price: float | None  # 配股价
    text: str
    source: str = "eastmoney"


def _f(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        s = str(v).strip()
        if s in ("", "-", "--", "None"):
            return None
        try:
            x = float(s)
        except ValueError:
            return None
    return x if math.isfinite(x) else None


def _price(v: Any) -> float | None:
    """价格必须是正数；0、负数当作没有。"""
    x = _f(v)
    return x if x is not None and x > 0 else None


# ---------------------------------------------------------------- HTTP
@dataclass
class Http:
    """限频 + 有限重试。proxy 来自本机 env.yaml，没配就用系统代理设置。"""

    proxy: str | None = None
    min_interval: float = 0.25
    retries: int = 2
    _last: dict[str, float] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _session: Any = None

    def _sess(self):
        if self._session is None:
            import requests

            s = requests.Session()
            s.headers["User-Agent"] = UA
            if self.proxy:
                s.proxies = {"http": self.proxy, "https": self.proxy}
            self._session = s
        return self._session

    def _wait(self, host: str) -> None:
        with self._lock:
            gap = time.monotonic() - self._last.get(host, 0.0)
            if gap < self.min_interval:
                time.sleep(self.min_interval - gap)
            self._last[host] = time.monotonic()

    def get(self, url: str, params: dict | None = None, headers: dict | None = None,
            data: dict | None = None, encoding: str | None = None) -> str:
        host = re.sub(r"^https?://([^/]+).*$", r"\1", url)
        err: Exception | None = None
        for k in range(self.retries + 1):
            self._wait(host)
            try:
                s = self._sess()
                if data is not None:
                    r = s.post(url, data=data, headers=headers, timeout=TIMEOUT)
                else:
                    r = s.get(url, params=params, headers=headers, timeout=TIMEOUT)
                if r.status_code != 200:
                    raise SourceError(f"{host} 返回 HTTP {r.status_code}")
                if encoding:
                    r.encoding = encoding
                return r.text
            except Exception as e:  # noqa: BLE001  网络错误统一重试
                err = e
                if k < self.retries:
                    time.sleep(0.8 * (k + 1))
        raise SourceError(f"{host} 请求失败：{str(err)[:160]}")


# ---------------------------------------------------------------- 解析器（纯函数，便于测试）
def parse_em_kline(text: str, sec: Sec) -> list[Bar]:
    doc = json.loads(text)
    data = doc.get("data") or {}
    out = []
    for line in data.get("klines") or []:
        p = line.split(",")
        if len(p) < 6:
            continue
        vol = _f(p[5])
        if vol is not None and sec.market == "A":
            vol *= 100
        close = _price(p[2])
        if close is None:
            continue
        out.append(Bar(sec.code, p[0], _f(p[1]), _f(p[3]), _f(p[4]), close, vol,
                       _f(p[6]) if len(p) > 6 else None, "eastmoney"))
    return out


def parse_tencent_kline(text: str, sec: Sec) -> list[Bar]:
    doc = json.loads(text)
    node = ((doc.get("data") or {}).get(sec.tencent)) or {}
    # 只要不复权的 day；只给了前复权 qfqday 就算这个来源失败，不能混进不复权日线
    if "day" not in node and node.get("qfqday"):
        raise SourceError("腾讯只返回了前复权日线")
    rows = node.get("day") or []
    out = []
    for r in rows:
        if not isinstance(r, list) or len(r) < 6:
            continue
        close = _price(r[2])
        if close is None:
            continue
        vol = _f(r[5])
        if vol is not None and sec.market == "A":
            vol *= 100
        out.append(Bar(sec.code, r[0], _f(r[1]), _f(r[3]), _f(r[4]), close, vol, None, "tencent"))
    return out


def parse_sina_kline(text: str, sec: Sec) -> list[Bar]:
    rows = json.loads(text) if text.strip() not in ("", "null") else []
    out = []
    for r in rows or []:
        close = _price(r.get("close"))
        if close is None:
            continue
        out.append(Bar(sec.code, r["day"][:10], _f(r.get("open")), _f(r.get("high")), _f(r.get("low")),
                       close, _f(r.get("volume")), None, "sina"))
    return out


def parse_em_ulist(text: str) -> list[Snap]:
    doc = json.loads(text)
    out = []
    for r in ((doc.get("data") or {}).get("diff") or []):
        mkt, num = r.get("f13"), str(r.get("f12") or "")
        try:
            code = normalize(f"{mkt}.{num}" if mkt is not None else num)
        except ValueError:
            continue
        # 停牌、退市等情况东财把没有的字段写成 "-"：这一只没有日期，不能让整批失败
        ts = _f(r.get("f124"))
        d = (dt.datetime.fromtimestamp(int(ts), dt.UTC) + dt.timedelta(hours=8)).date().isoformat() if ts else ""
        mv = _f(r.get("f20"))
        out.append(Snap(code, d, _price(r.get("f2")), _price(r.get("f18")), _f(r.get("f115")), _f(r.get("f23")),
                        mv / 1e8 if mv else None, "eastmoney", True))
    return out


def parse_tencent_quote(text: str) -> list[Snap]:
    out = []
    for m in re.finditer(r'v_(\w+?)="([^"]*)"', text):
        sym, body = m.group(1), m.group(2)
        p = body.split("~")
        if len(p) < 47:
            continue
        try:
            code = normalize(sym)
        except ValueError:
            continue
        is_hk = sym.startswith("hk")
        t = p[30]
        d = t.replace("/", "-")[:10] if is_hk else (f"{t[:4]}-{t[4:6]}-{t[6:8]}" if len(t) >= 8 else "")
        try:
            d = dt.date.fromisoformat(d).isoformat()
        except ValueError:
            d = ""  # 停牌等情况的脏日期：当作没有，不写进估值表
        # A 股：39 = PE-TTM、46 = PB；港股字段排布不同：39 是静态 PE，57 = PE-TTM、58 = PB
        # （2026-12-21 对东财 f115 / f23 核对过）
        if is_hk:
            pe, pb = (_f(p[57]), _f(p[58])) if len(p) > 58 else (None, None)
        else:
            pe, pb = _f(p[39]), _f(p[46])
        out.append(Snap(code, d, _price(p[3]), _price(p[4]), pe, pb, _f(p[45]), "tencent", False))
    return out


def parse_sina_fx(text: str) -> list[FxPoint]:
    out = []
    names = {"fx_shkdcny": "HKD/CNY", "fx_susdcny": "USD/CNY"}
    for m in re.finditer(r'hq_str_(fx_\w+)="([^"]*)"', text):
        pair = names.get(m.group(1))
        p = m.group(2).split(",")
        if not pair or len(p) < 3:
            continue
        rate = _f(p[1])
        d = next((x for x in reversed(p) if re.match(r"^\d{4}-\d{2}-\d{2}$", x)), "")
        if rate and d:
            out.append(FxPoint(pair, d, rate, "sina", "即期"))
    return out


def parse_chinamoney(text: str) -> list[FxPoint]:
    doc = json.loads(text)
    pairs = (doc.get("data") or {}).get("searchlist") or []
    out = []
    for r in doc.get("records") or []:
        for pair, v in zip(pairs, r.get("values") or [], strict=False):
            x = _f(v)
            if x and pair in ("HKD/CNY", "USD/CNY"):
                out.append(FxPoint(pair, r["date"], x, "chinamoney", "中间价"))
    return out


def em_rows(text: str) -> tuple[list[dict], int]:
    """东财数据中心的 (记录, 总页数)。9201 是“查询条件下没有记录”，不算失败。"""
    doc = json.loads(text)
    if not doc.get("success"):
        if doc.get("code") == 9201:
            return [], 1
        raise SourceError(f"东财数据中心：{doc.get('message') or '返回失败'}")
    r = doc.get("result") or {}
    return r.get("data") or [], int(r.get("pages") or 1)


def _ex_date(r: dict) -> str:
    return str(r.get("EX_DIVIDEND_DATE") or "")[:10].replace("/", "-")


def parse_em_bonus(text: str) -> list[CorpAction]:
    """A 股分红送转。BONUS_IT_RATIO 是每 10 股送转合计，PRETAX_BONUS_RMB 是每 10 股税前派现。"""
    return [
        CorpAction(normalize(r["SECUCODE"]), _ex_date(r), "分红送转", (_f(r.get("BONUS_IT_RATIO")) or 0.0) / 10,
                   (_f(r.get("PRETAX_BONUS_RMB")) or 0.0) / 10, None, r.get("IMPL_PLAN_PROFILE") or "")
        for r in em_rows(text)[0] if _ex_date(r)
    ]


def parse_em_allot(text: str) -> list[CorpAction]:
    """A 股配股。除权参考价按实际认购的股数算，不按方案比例；缺股数时才用方案比例。"""
    out = []
    for r in em_rows(text)[0]:
        if not _ex_date(r):
            continue
        plan, price = _f(r.get("PLACING_RATIO")), _f(r.get("ISSUE_PRICE"))
        num, before = _f(r.get("ISSUE_NUM")), _f(r.get("TOTAL_SHARES_BEFORE"))
        ratio = num / before if num and before else plan / 10 if plan else None
        out.append(CorpAction(normalize(r["SECUCODE"]), _ex_date(r), "配股", ratio if price else None, 0.0, price,
                              f"10配{plan or 0:g}股，配股价{price or 0:g}元"))
    return out


_HK_OWN = re.compile(r"^每([\d.]*)股(?:派送|送|转增|转)([\d.]+)股$")


def hk_share_ratio(text: str) -> float | None:
    """港股方案文字 → 每 1 股新增几股。分派现金、别家公司股份、信托单位、认股权证的，自己的股数不变，为 0；
    出现送、转、拆、合、供股等字样却读不懂比例时返回 None，由调用方停算，不猜。"""
    total = 0.0
    for part in re.split(r"[,，;；]", re.sub(r"[(（][^)）]*[)）]", "", text or "")):
        part = part.strip()
        m = _HK_OWN.match(part)
        if m:
            total += float(m.group(2)) / float(m.group(1) or 1)
        elif "认股权证" in part:
            continue
        elif re.search(r"红股|转增|拆|合并|供股|配股", part):
            return None  # 要先于“分派”判断：“分派红股”改的是自己的股数
        elif re.search(r"分派|获发", part):
            continue
        elif re.search(r"送|转", part):
            return None
    return total


def parse_em_hk_div(text: str) -> list[CorpAction]:
    """港股分红送转。A+H 公司两地除权日可以差一个多月，港股代码只看这张表。"""
    out = []
    for r in em_rows(text)[0]:
        if _ex_date(r):
            plan = r.get("PLAN_EXPLAIN") or ""
            out.append(CorpAction(normalize(r["SECUCODE"]), _ex_date(r), "分红送转", hk_share_ratio(plan), None, None, plan))
    return out


# ---------------------------------------------------------------- 来源
class Sources:
    """把 HTTP 和解析器串起来；测试里替换 http.get 即可离线跑。"""

    BAR_ORDER = ("eastmoney", "tencent", "sina")

    def __init__(self, http: Http | None = None) -> None:
        self.http = http or Http()

    # 日线
    def bars_eastmoney(self, sec: Sec, start: dt.date, end: dt.date) -> list[Bar]:
        t = self.http.get(
            "https://push2his.eastmoney.com/api/qt/stock/kline/get",
            params={"secid": sec.eastmoney, "fields1": "f1,f2,f3", "fields2": "f51,f52,f53,f54,f55,f56,f57",
                    "klt": "101", "fqt": "0", "beg": start.strftime("%Y%m%d"), "end": end.strftime("%Y%m%d")},
        )
        return parse_em_kline(t, sec)

    def bars_tencent(self, sec: Sec, start: dt.date, end: dt.date) -> list[Bar]:
        n = (end - start).days + 10
        t = self.http.get(
            "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
            params={"param": f"{sec.tencent},day,{start.isoformat()},{end.isoformat()},{min(n, 2000)},"},
        )
        return parse_tencent_kline(t, sec)

    def bars_sina(self, sec: Sec, start: dt.date, end: dt.date) -> list[Bar]:
        if sec.market != "A":
            raise SourceError("新浪日线只支持 A 股")
        n = min(1023, int((dt.date.today() - start).days * 0.75) + 10)
        t = self.http.get(
            "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData",
            params={"symbol": sec.sina_daily, "scale": "240", "ma": "no", "datalen": str(max(n, 5))},
            headers={"Referer": "https://finance.sina.com.cn"},
        )
        return parse_sina_kline(t, sec)

    def bars(self, sec: Sec, start: dt.date, end: dt.date,
             order: tuple[str, ...] | None = None) -> tuple[list[Bar], list[str]]:
        """按顺序换源，返回 (日线, 失败说明)。只保留 [start, end] 内的日期（去掉盘中未收盘的当天）。"""
        errors = []
        for name in order or self.BAR_ORDER:
            if name == "sina" and sec.market != "A":
                continue  # 新浪日线只有 A 股
            try:
                got = getattr(self, f"bars_{name}")(sec, start, end)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}：{str(e)[:120]}")
                continue
            got = [b for b in got if start.isoformat() <= b.date <= end.isoformat()]
            if got:
                return got, errors
            errors.append(f"{name}：没有返回 {start}～{end} 的数据")
        return [], errors

    # 当日估值
    def snaps_primary(self, secs: list[Sec]) -> list[Snap]:
        out = []
        for i in range(0, len(secs), 80):
            chunk = secs[i:i + 80]
            t = self.http.get(
                "https://push2.eastmoney.com/api/qt/ulist.np/get",
                params={"fltt": "2", "secids": ",".join(s.eastmoney for s in chunk),
                        "fields": "f2,f12,f13,f14,f18,f20,f23,f115,f124"},
            )
            out += parse_em_ulist(t)
        return out

    def snaps_backup(self, secs: list[Sec]) -> list[Snap]:
        out = []
        for i in range(0, len(secs), 60):
            chunk = secs[i:i + 60]
            t = self.http.get("https://qt.gtimg.cn/q=" + ",".join(s.tencent for s in chunk), encoding="gbk")
            out += parse_tencent_quote(t)
        return out

    # 除权事件
    def _datacenter(self, report: str, codes: list[str], columns: str, parser) -> list[CorpAction]:
        out, page = [], 1
        while True:
            t = self.http.get(
                "https://datacenter-web.eastmoney.com/api/data/v1/get",
                params={"reportName": report, "columns": columns, "pageSize": "500", "pageNumber": str(page),
                        "sortColumns": "SECUCODE,EX_DIVIDEND_DATE", "sortTypes": "1,-1",
                        "filter": "(SECUCODE in (" + ",".join(f'"{c}"' for c in codes) + "))"},
            )
            out += parser(t)
            if page >= em_rows(t)[1]:
                return out
            page += 1

    def corp_actions(self, secs: list[Sec]) -> tuple[list[CorpAction], dict[str, str]]:
        """每只证券的全部历史除权事件，返回 (事件, {没核对到的代码: 原因})。
        一批里任何一张表失败，这一批都算没核对到，不返回半份。"""
        base = "SECUCODE,EX_DIVIDEND_DATE,"
        tables = {
            "A": [("RPT_SHAREBONUS_DET", base + "BONUS_IT_RATIO,PRETAX_BONUS_RMB,IMPL_PLAN_PROFILE", parse_em_bonus),
                  ("RPT_IPO_ALLOTMENT", base + "PLACING_RATIO,ISSUE_PRICE,ISSUE_NUM,TOTAL_SHARES_BEFORE", parse_em_allot)],
            "HK": [("RPT_HKF10_MAIN_DIVBASIC", base + "PLAN_EXPLAIN", parse_em_hk_div)],
        }
        out: list[CorpAction] = []
        failed: dict[str, str] = {}
        for market, reports in tables.items():
            mine = [s for s in secs if s.market == market]
            for i in range(0, len(mine), 40):
                chunk = {s.code: f"{s.num}.{s.exch.upper()}" for s in mine[i:i + 40]}
                try:
                    got = [a for r, cols, fn in reports for a in self._datacenter(r, list(chunk.values()), cols, fn)]
                except Exception as e:  # noqa: BLE001
                    failed.update(dict.fromkeys(chunk, str(e)[:160]))
                    continue
                out += [a for a in got if a.code in chunk]
        return out, failed

    # 汇率
    def fx_history(self, start: dt.date, end: dt.date) -> list[FxPoint]:
        out: list[FxPoint] = []
        # 中间价接口单次跨度不宜过长，按 6 个月一段取
        s = start
        while s <= end:
            e = min(end, s + dt.timedelta(days=180))
            page = 1
            while True:
                t = self.http.get(
                    "https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew",
                    data={"startDate": s.isoformat(), "endDate": e.isoformat(), "currency": "USD/CNY,HKD/CNY",
                          "pageNum": str(page), "pageSize": "200"},
                    headers={"Referer": "https://www.chinamoney.com.cn/chinese/bkccpr/"},
                )
                got = parse_chinamoney(t)
                out += got
                total_pages = (json.loads(t).get("data") or {}).get("pageTotal") or 1
                if page >= int(total_pages) or not got:
                    break
                page += 1
            s = e + dt.timedelta(days=1)
        return out

    def fx_spot(self) -> list[FxPoint]:
        t = self.http.get("https://hq.sinajs.cn/list=fx_shkdcny,fx_susdcny",
                          headers={"Referer": "https://finance.sina.com.cn"}, encoding="gb18030")
        return parse_sina_fx(t)
