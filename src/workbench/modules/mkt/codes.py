"""证券代码写法互转（技术设计 6.5）：工作台内部一律用 Wind 写法（600519.SH、2319.HK），
公网接口各有各的写法，转换规则写死在这里，逐条有单元测试（tests/test_mkt.py）。

| Wind        | 腾讯 / 新浪日线 | 新浪实时     | 东方财富 secid |
| ----------- | --------------- | ------------ | -------------- |
| 600519.SH   | sh600519        | sh600519     | 1.600519       |
| 000858.SZ   | sz000858        | sz000858     | 0.000858       |
| 920001.BJ   | bj920001        | bj920001     | 0.920001       |
| 2319.HK     | hk02319         | rt_hk02319   | 116.02319      |

港股：Wind 写法去掉前导零（0700.HK 保留到 4 位），公网写法补足 5 位。
双柜台：港股人民币柜台是另一个代码（腾讯 00700 港币柜台 / 80700 人民币柜台），报价币种不同，
不能混为一条序列；DUAL_COUNTERS 列明已知的配对，人民币柜台按 CNY 计价。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 港币柜台 → 人民币柜台（2023-06 港交所首批双柜台，常见的几家；不在表里的 8xxxx 代码也按人民币柜台处理）
DUAL_COUNTERS: dict[str, str] = {
    "0700.HK": "80700.HK",  # 腾讯控股
    "9988.HK": "89988.HK",  # 阿里巴巴
    "3690.HK": "83690.HK",  # 美团
    "1810.HK": "81810.HK",  # 小米集团
    "9618.HK": "89618.HK",  # 京东集团
    "0388.HK": "80388.HK",  # 香港交易所
    "9999.HK": "89999.HK",  # 网易
    "9888.HK": "89888.HK",  # 百度集团
    "1024.HK": "81024.HK",  # 快手
    "2020.HK": "82020.HK",  # 安踏体育
    "0941.HK": "80941.HK",  # 中国移动
}
RMB_COUNTER_OF = {v: k for k, v in DUAL_COUNTERS.items()}

_A = re.compile(r"^(\d{6})\.(SH|SZ|BJ)$")
_HK = re.compile(r"^(\d{1,5})\.HK$")


class CodeError(ValueError):
    pass


@dataclass(frozen=True)
class Sec:
    code: str  # Wind 写法
    market: str  # A / HK
    num: str  # 交易所数字代码（A 股 6 位、港股 5 位）
    exch: str  # sh / sz / bj / hk

    @property
    def tencent(self) -> str:
        return f"{self.exch}{self.num}"

    @property
    def sina(self) -> str:
        """新浪实时行情：港股前缀 rt_hk。"""
        return f"rt_hk{self.num}" if self.market == "HK" else f"{self.exch}{self.num}"

    @property
    def sina_daily(self) -> str:
        return f"{self.exch}{self.num}"

    @property
    def eastmoney(self) -> str:
        prefix = {"sh": "1", "sz": "0", "bj": "0", "hk": "116"}[self.exch]
        return f"{prefix}.{self.num}"

    @property
    def currency(self) -> str:
        if self.market == "A":
            return "CNY"
        return "CNY" if is_rmb_counter(self.code) else "HKD"


def hk_wind(num: str | int) -> str:
    """港股数字代码 → Wind 写法：去前导零后不足 4 位补到 4 位（00700 → 0700.HK，02319 → 2319.HK）。"""
    s = str(num).strip()
    if not s.isdigit() or len(s) > 5 or int(s) == 0:
        raise CodeError(f"港股代码不合法：{num}")
    return f"{int(s):04d}.HK"


def is_rmb_counter(code: str) -> bool:
    m = _HK.match(code)
    if not m:
        return False
    return code in RMB_COUNTER_OF or (len(m.group(1)) == 5 and m.group(1).startswith("8"))


def parse(code: str) -> Sec:
    """Wind 写法 → Sec；也接受常见的公网写法（sh600519、hk02319、02319、600519）。"""
    c = normalize(code)
    m = _A.match(c)
    if m:
        return Sec(c, "A", m.group(1), m.group(2).lower())
    m = _HK.match(c)
    if m:
        return Sec(c, "HK", f"{int(m.group(1)):05d}", "hk")
    raise CodeError(f"不认识的代码：{code}")


def a_suffix(num: str) -> str:
    """6 位 A 股代码补交易所后缀：6/9 开头沪市，0/2/3 深市，4/8/92 北交所。"""
    if num.startswith(("92", "4", "8")):
        return "BJ"
    if num.startswith(("6", "9")):
        return "SH"
    if num.startswith(("0", "2", "3")):
        return "SZ"
    raise CodeError(f"判断不了交易所：{num}")


def normalize(code: str) -> str:
    """各种写法 → Wind 写法。不带后缀的 6 位数字按 A 股、1–5 位数字按港股。"""
    s = (code or "").strip().upper().replace(" ", "")
    if not s:
        raise CodeError("代码为空")
    m = re.match(r"^(SH|SZ|BJ)(\d{6})$", s)
    if m:
        return f"{m.group(2)}.{m.group(1)}"
    m = re.match(r"^(?:RT_)?HK(\d{1,5})$", s)
    if m:
        return hk_wind(m.group(1))
    m = re.match(r"^(\d{1,5})\.HK$", s)
    if m:
        return hk_wind(m.group(1))
    m = re.match(r"^(\d{6})\.(SH|SZ|BJ)$", s)
    if m:
        return s
    m = re.match(r"^\d+\.(\d{5})$", s)  # 东方财富 116.00700
    if m and s.startswith("116."):
        return hk_wind(m.group(1))
    m = re.match(r"^([01])\.(\d{6})$", s)
    if m:
        return f"{m.group(2)}.{a_suffix(m.group(2))}"
    if s.isdigit() and len(s) == 6:
        return f"{s}.{a_suffix(s)}"
    if s.isdigit() and len(s) <= 5:
        return hk_wind(s)
    raise CodeError(f"不认识的代码：{code}")
