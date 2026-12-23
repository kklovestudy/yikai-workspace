"""PB-ROE 的四种增长模式：先把公司归类，再按该类的公式算合理 PB。

公式来自用户的《PB-ROE 估值框架与四类公司测算》，测试里逐格核对了文档的表格。R 是年初口径的 ROE（净利润 ÷ 年初净资产），
d 是分红率，r 是股权要求回报率，都用小数。

| 类型 | 归类 | 合理 PB |
| --- | --- | --- |
| 1 稳定增长 | 有增长，分红率不低于 30% | 前 5 年按 R(1-d) 增长，之后增长 2%、ROE 不变 |
| 2 低分红无增长 | 没有增长，分红率低于 50% | 经营利润不变，留存的现金只赚 4% |
| 3 高增长后降速 | 有增长，分红率低于 30% | 前 4 年维持 R，第 5 年降到 15%，之后 10%、全部分红 |
| 4 高分红无增长 | 没有增长，分红率不低于 50% | 同 2；全部分红时就是 R ÷ (r + 利润降幅) |

文档没有写怎么归类，上面的分界是工作台补的。第 2、4 类合用一个公式：dRr ÷ [(r + a)(r - c(1-d))]，a 是利润每年的降幅。
a = 0 时是文档第 2 类，d = 1 时是文档第 4 类，这样分红率在分界两边时合理 PB 不会跳变。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TYPES = {1: "稳定增长", 2: "低分红无增长", 3: "高增长后降速", 4: "高分红无增长"}


def start_roe(avg_roe: pd.Series, d: pd.Series) -> pd.Series:
    """平均净资产口径的 ROE 换算成年初口径，直接算不了时才用。平均净资产 ≈ 年初 ×（1 + R(1-d)/2），反解出 R。"""
    return avg_roe / (1 - avg_roe * (1 - d) / 2)


def implied_roe(pb: pd.Series, d: pd.Series, r: float) -> pd.Series:
    """现价隐含的 ROE：由永续增长公式 PB = dR ÷ (r - R(1-d)) 反解。"""
    return pb * r / (d + pb * (1 - d))


def classify(growth: pd.Series, d: pd.Series, growth_min: float, low: float, high: float) -> pd.Series:
    grow = np.where(d >= low, 1, 3)
    flat = np.where(d >= high, 4, 2)
    t = pd.Series(np.where(growth >= growth_min, grow, flat), index=growth.index, dtype=float)
    return t.where(growth.notna() & d.notna())


def steady(roe: pd.Series, d: pd.Series, r: float, years: int = 5, g_end: float = 0.02) -> pd.Series:
    a = 1 + roe * (1 - d)
    early = sum(d * roe * a ** (t - 1) / (1 + r) ** t for t in range(1, years + 1))
    return early + (a / (1 + r)) ** years * (roe - g_end) / (r - g_end)


def fading(roe: pd.Series, d: pd.Series, r: float, years: int = 4, roe_mid: float = 0.15, d_mid: float = 0.5,
           roe_end: float = 0.10) -> pd.Series:
    """降速后的 ROE 不高于公司现在的 ROE。"""
    a = 1 + roe * (1 - d)
    mid, end = roe.clip(upper=roe_mid), roe.clip(upper=roe_end)
    early = sum(d * roe * a ** (t - 1) / (1 + r) ** t for t in range(1, years + 1))
    late = d_mid * mid + (1 + mid * (1 - d_mid)) * end / r
    return early + a**years * late / (1 + r) ** (years + 1)


def flat(roe: pd.Series, d: pd.Series, r: float, drop: pd.Series, cash: float = 0.04) -> pd.Series:
    return d * roe * r / ((r + drop) * (r - cash * (1 - d)))


def fair_pb(kind: pd.Series, roe: pd.Series, d: pd.Series, growth: pd.Series, r: float, drop_max: float) -> pd.Series:
    """按各自的类型算合理 PB；ROE 不为正或没有归类的为空。利润在降的，按过去三年的降幅一直降，最多 drop_max。"""
    out = flat(roe, d, r, (-growth).clip(0, drop_max))
    out = out.where(kind != 1, steady(roe, d, r)).where(kind != 3, fading(roe, d, r))
    return out.where((roe > 0) & kind.notna())
