"""PB-ROE 的三种类型各有合理 PB 公式；高增长公司另列观察名单，只反推现价要求 ROE 再维持几年。

公式来自用户的《PB-ROE 估值框架与四类公司测算》，测试里逐格核对了文档的表格。R 是年初口径的 ROE（净利润 ÷ 年初净资产），
d 是分红率，r 是股权要求回报率，都用小数。

| 类型 | 归类 | 合理 PB |
| --- | --- | --- |
| 稳定增长 | 有增长，又不是高增长 | 前 5 年按 q(1-d) 增长，之后增长 2%，但不超过前 5 年的增速。q 是留存利润再投资的回报率 |
| 低分红无增长 | 没有增长，分红率低于 50% | 经营利润不变，留存的现金只赚 4% |
| 高分红无增长 | 没有增长，分红率不低于 50% | 同上；全部分红时就是 R ÷ (r + 利润降幅) |
| 高增长（观察） | 营收增速高 | 不算。文档第 3 类的公式倒过来用：假设 ROE 先维持几年，再降到 15%、10%，求年数 |

文档的稳定增长公式假设留存利润也能赚到 R，等于 q = R。用户认为新项目的回报率明显低于 ROE、分红是好事，所以 q 单独设一个上限：
原有业务照旧赚 R，新投进去的钱只赚 q。q 低于 r 时，分红越多合理 PB 越高；q 等于 r 时和分红率无关。
长期增速也要靠留存换来，不超过前 5 年的增速，免得分红多的公司第 6 年起反而要少分红；全部分红时正好是 R ÷ r。

文档没有写怎么归类，分界是工作台补的。高增长公司不参与选股是用户定的：高增长能维持几年、之后降到多少都是主观假设，
算出来的合理 PB 不能和别的公司放在一起排名。

两种无增长合用一个公式：dRr ÷ [(r + a)(r - c(1-d))]，a 是利润每年的降幅。a = 0 时是文档第 2 类，d = 1 时是文档第 4 类，
这样分红率在分界两边时合理 PB 不会跳变。
稳定增长和无增长之间，增速在分界上下 2 个百分点以内时两个公式按位置加权，也不会跳变。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

STEADY, LOW, HIGH, GROWTH = 1, 2, 3, 9
TYPES = {STEADY: "稳定增长", LOW: "低分红无增长", HIGH: "高分红无增长"}
WATCH = "高增长（观察）"
HOLD_MAX = 30  # 反推年数最多算到这么多年
ROE_MAX = 1.0  # 反推 ROE 最多算到 100%


def start_roe(avg_roe: pd.Series, d: pd.Series) -> pd.Series:
    """平均净资产口径的 ROE 换算成年初口径，直接算不了时才用。平均净资产 ≈ 年初 ×（1 + R(1-d)/2），反解出 R。"""
    base = 1 - avg_roe * (1 - d) / 2  # 不为正时公式不成立（平均口径 ROE 高到 200% 上下），直接相除会翻号
    return avg_roe / base.where(base > 0)


def implied_roe(pb: pd.Series, d: pd.Series, r: float) -> pd.Series:
    """现价隐含的 ROE：由永续增长公式 PB = dR ÷ (r - R(1-d)) 反解。"""
    return pb * r / (d + pb * (1 - d))


def classify(growth: pd.Series, d: pd.Series, sales: pd.Series, growth_min: float, high: float, fast: float) -> pd.Series:
    """growth 是净利增速，sales 是营收增速。营收增速不低于 fast 的算高增长，不看净利；算不出营收增速的按其余三类归。"""
    quick = sales >= fast
    t = pd.Series(np.select([quick, growth >= growth_min, d >= high], [GROWTH, STEADY, HIGH], LOW), index=growth.index,
                  dtype=float)
    return t.where(quick | (growth.notna() & d.notna()))


def steady(roe: pd.Series, d: pd.Series, r: float, years: int = 5, g_end: float = 0.02, reinvest: float = ROE_MAX) -> pd.Series:
    """reinvest：留存利润再投资的回报率上限，不会超过公司自己的 ROE。默认不设上限，就是文档的公式。"""
    q = roe.clip(upper=reinvest)
    a = 1 + q * (1 - d)
    g = (a - 1).clip(upper=g_end)
    early = sum(d * roe * a ** (t - 1) / (1 + r) ** t for t in range(1, years + 1))
    # 终值里为了增长要留下的比例是 g ÷ q；q 为 0 时取它趋近 0 的值 1 - d。要求回报率不高于长期增速时公式不成立
    kept = (g / q.where(q > 0)).where(q != 0, 1 - d)
    return early + (a / (1 + r)) ** years * roe * (1 - kept) / (r - g).where(g < r)


def fading(roe: pd.Series, d: pd.Series, r: float, years: int = 4, roe_mid: float = 0.15, d_mid: float = 0.5,
           roe_end: float = 0.10) -> pd.Series:
    """高增长 years 年后降速。降速后的 ROE 不高于公司现在的 ROE。"""
    a = 1 + roe * (1 - d)
    mid, end = roe.clip(upper=roe_mid), roe.clip(upper=roe_end)
    early = sum(d * roe * a ** (t - 1) / (1 + r) ** t for t in range(1, years + 1))
    late = d_mid * mid + (1 + mid * (1 - d_mid)) * end / r
    return early + a**years * late / (1 + r) ** (years + 1)


def flat(roe: pd.Series, d: pd.Series, r: float, drop: pd.Series, cash: float = 0.04) -> pd.Series:
    fall, spread = r + drop, r - cash * (1 - d)
    return d * roe * r / (fall.where(fall > 0) * spread.where(spread > 0))


def fair_pb(kind: pd.Series, roe: pd.Series, d: pd.Series, growth: pd.Series, r: float, drop_max: float,
            band: tuple[float, float], reinvest: float = ROE_MAX) -> pd.Series:
    """按各自的类型算合理 PB；ROE 不为正、没有归类和高增长的为空。利润在降的，按过去三年的降幅一直降，最多 drop_max。

    band：增速在这两个数之间时，稳定增长和无增长两个公式按增速的位置加权，免得差零点几个百分点合理 PB 就跳一截。"""
    low, high = band
    w = ((growth - low) / (high - low)).clip(0, 1) if high > low else (growth >= high).astype(float)
    out = w * steady(roe, d, r, reinvest=reinvest) + (1 - w) * flat(roe, d, r, (-growth).clip(0, drop_max))
    return out.where((roe > 0) & kind.isin(list(TYPES)))


def required_roe(pb: pd.Series, kind: pd.Series, d: pd.Series, growth: pd.Series, r: float, drop_max: float,
                 band: tuple[float, float], reinvest: float = ROE_MAX) -> pd.Series:
    """fair_pb 倒过来：ROE 要到多少，合理 PB 才等于现价。ROE 到 ROE_MAX 还不够的、没有合理 PB 的为空。"""
    lo, hi = pd.Series(0.0, index=pb.index), pd.Series(ROE_MAX, index=pb.index)

    def fair(roe: pd.Series) -> pd.Series:
        return fair_pb(kind, roe, d, growth, r, drop_max, band, reinvest)

    ok = (pb > 0) & (fair(hi) >= pb)
    for _ in range(40):  # 合理 PB 随 ROE 单调上升，二分即可
        mid = (lo + hi) / 2
        up = fair(mid) < pb
        lo, hi = lo.where(~up, mid), hi.where(up, mid)
    return hi.where(ok)


def hold_years(pb: pd.Series, roe: pd.Series, d: pd.Series, r: float) -> pd.Series:
    """现价要求现在的 ROE 至少再维持几年（整年）。HOLD_MAX 年还撑不起现价的，以及 PB、ROE、要求回报率不为正的为空。"""
    out = pd.Series(np.nan, index=pb.index)
    for n in range(HOLD_MAX + 1):
        out = out.mask(out.isna() & (fading(roe, d, r, years=n) >= pb), n)
    return out.where((pb > 0) & (roe > 0) & (r > 0))
