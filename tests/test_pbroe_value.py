"""三种类型的合理 PB 和高增长公司的反推：逐格核对《PB-ROE 估值框架与四类公司测算》里的表格。"""

from __future__ import annotations

import pandas as pd
import pytest

from workbench.modules.quant import pbroe_value as v

BAND = (0.03, 0.07)
RATES = (0.08, 0.10, 0.12)
ROES = (0.08, 0.10, 0.12, 0.15, 0.20, 0.25)


def s(*x: float) -> pd.Series:
    return pd.Series(x, dtype=float)


def check(table: dict[float, list[float]], calc) -> None:
    """table：要求回报率 → 一列 PB，文档只写两位小数。"""
    for r, want in table.items():
        assert calc(r).tolist() == pytest.approx(want, abs=0.0051), r


def test_steady():
    """表 2，以及前 5 年分红率 40%、60%、80% 的敏感性。"""
    check({0.08: [1.00, 1.36, 1.75, 2.37, 3.56, 4.92], 0.10: [0.74, 1.00, 1.28, 1.73, 2.58, 3.56],
           0.12: [0.58, 0.78, 1.00, 1.35, 2.00, 2.75]}, lambda r: v.steady(s(*ROES), s(*[0.6] * 6), r))
    check({0.10: [2.84, 2.58, 2.35]}, lambda r: v.steady(s(0.2, 0.2, 0.2), s(0.4, 0.6, 0.8), r))


def test_reinvest():
    """留存利润只赚 q：不高于 ROE；q 低于要求回报率时分红越多越值钱，等于时和分红率无关，不设上限就是文档公式。"""
    roe, d = s(*[0.18] * 4), s(0, 0.2, 0.5, 0.8)
    assert v.steady(roe, d, 0.10).tolist() == pytest.approx([2.841, 2.611, 2.312, 2.065], abs=0.001)
    assert v.steady(roe, d, 0.10, reinvest=0.08).is_monotonic_increasing
    assert v.steady(roe, d, 0.10, reinvest=0.10).tolist() == pytest.approx([1.8] * 4)
    # 长期增速不超过前 5 年：全部分红就是 R ÷ r；分红 80%、只赚 6% 时一直增长 1.2%；分红不到三分之二的仍是 2%
    top = v.steady(s(0.18, 0.18), s(1, 0.8), 0.10, reinvest=0.06)
    assert top.tolist() == pytest.approx([1.8, 0.18 * 0.8 / (0.10 - 0.012)])
    low = s(*[0.07] * 4)
    assert v.steady(low, d, 0.10, reinvest=0.08).tolist() == pytest.approx(v.steady(low, d, 0.10).tolist())
    # 逐年算一遍：原有净资产 1 一直赚 18%，每年留下的利润加进去只赚 8%，5 年后留存只够维持 2% 增长
    e, pv = 0.18, 0.0
    for t in range(1, 6):
        pv += e * 0.5 / 1.1**t
        e += e * 0.5 * 0.08
    pv += e * (1 - 0.02 / 0.08) / (0.10 - 0.02) / 1.1**5
    assert v.steady(s(0.18), s(0.5), 0.10, reinvest=0.08)[0] == pytest.approx(pv)


def test_flat():
    """表 3、表 4（低分红、留存现金赚 4%），表 5（全分红），表 9（全分红且利润下降）。"""
    zero = s(*[0.0] * 6)
    check({0.08: [0.69, 0.86, 1.00], 0.10: [0.50, 0.63, 0.75], 0.12: [0.39, 0.50, 0.60]},
          lambda r: v.flat(s(*[0.12] * 3), s(0.3, 0.4, 0.5), r, s(0, 0, 0)))
    check({0.08: [0.57, 0.71, 0.86, 1.07, 1.43, 1.79], 0.10: [0.42, 0.53, 0.63, 0.79, 1.05, 1.32],
           0.12: [0.33, 0.42, 0.50, 0.63, 0.83, 1.04]}, lambda r: v.flat(s(*ROES), s(*[0.4] * 6), r, zero))
    check({0.08: [1.00, 1.25, 1.50, 1.88, 2.50, 3.13], 0.10: [0.80, 1.00, 1.20, 1.50, 2.00, 2.50],
           0.12: [0.67, 0.83, 1.00, 1.25, 1.67, 2.08]}, lambda r: v.flat(s(*ROES), s(*[1.0] * 6), r, zero))
    check({0.08: [2.50, 2.00, 1.54], 0.10: [2.00, 1.67, 1.33], 0.12: [1.67, 1.43, 1.18]},
          lambda r: v.flat(s(0.2, 0.2, 0.2), s(1, 1, 1), r, s(0, 0.02, 0.05)))


def test_fading():
    """表 6：前 4 年 35%，第 5 年 15%，之后 8%、10%、12%。"""
    table = {0.08: [2.44, 2.93, 3.42], 0.10: [1.88, 2.24, 2.60], 0.12: [1.51, 1.79, 2.06]}
    for i, end in enumerate((0.08, 0.10, 0.12)):
        check({r: [x[i]] for r, x in table.items()}, lambda r, end=end: v.fading(s(0.35), s(0.2), r, roe_end=end))
    # 现在的 ROE 本来就低于 10%：以后不会反而升上去
    assert v.fading(s(0.08), s(0.2), 0.10)[0] < 1


def test_implied_roe():
    pb, d = s(6.26, 2.89, 1.44, 2.30, 3.55, 0.74), s(0.799, 0.725, 0.602, 0.775, 0.5, 0.296)
    assert v.implied_roe(pb, d, 0.08).round(3).tolist() == pytest.approx([0.243, 0.152, 0.098, 0.142, 0.125, 0.073], abs=0.0011)
    assert v.implied_roe(pb, d, 0.10).round(3).tolist() == pytest.approx([0.304, 0.190, 0.123, 0.178, 0.156, 0.091], abs=0.0011)


def test_start_roe():
    """年初 100，赚 20，分 8，年末 112：平均口径 20/106，年初口径应还原成 20%。"""
    assert v.start_roe(s(20 / 106), s(0.4))[0] == pytest.approx(0.2)


def test_classify():
    growth, d = s(0.05, 0.05, 0.049, 0.049, -0.1, float("nan")), s(0.30, 0.29, 0.50, 0.49, 0.9, 0.5)
    k = v.classify(growth, d, s(*[0.1] * 5, float("nan")), 0.05, 0.5, 0.20)
    assert k.tolist()[:5] == [v.STEADY, v.STEADY, v.HIGH, v.LOW, v.HIGH] and pd.isna(k[5])
    # 高增长只看营收：利润翻倍但营收没涨的不算，营收涨但利润在降、算不出利润增速的也算；高增长不给合理 PB
    g, p, roe = s(0.1, 0.1, 0.6, -0.1, float("nan"), 0.1), s(*[0.6] * 6), s(*[0.15] * 6)
    q = v.classify(g, p, s(0.20, 0.199, 0.05, 0.3, 0.3, float("nan")), 0.05, 0.5, 0.20)
    assert q.tolist() == [v.GROWTH, v.STEADY, v.STEADY, v.GROWTH, v.GROWTH, v.STEADY]
    assert v.fair_pb(q, roe, p, g, 0.10, 0.05, BAND).isna().tolist() == [True, False, False, True, True, False]
    pb = v.fair_pb(k, s(*[0.15] * 6), d, growth, 0.10, 0.05, (0.05, 0.05))
    assert pb[0] == pytest.approx(v.steady(s(0.15), s(0.3), 0.10)[0]) and pd.isna(pb[5])
    assert pb[4] == pytest.approx(v.flat(s(0.15), s(0.9), 0.10, s(0.05))[0])  # 降幅按 5% 封顶
    assert v.fair_pb(s(1), s(-0.1), s(0.4), s(0.1), 0.10, 0.05, BAND).isna().all()


def test_hold_years():
    """文档表 6：35% 的 ROE 维持 4 年、之后降到 10%，值 2.24 倍。反过来问 2.24 倍要维持几年，应是 4 年。"""
    roe, d = s(*[0.35] * 5), s(*[0.2] * 5)
    exact = v.fading(s(0.35), s(0.2), 0.10, years=4)[0]
    got = v.hold_years(s(exact, exact + 0.01, 0.5, 1e6, float("nan")), roe, d, 0.10)
    assert got.tolist()[:3] == [4, 5, 0] and got[3:].isna().all()  # 太贵的、没有 PB 的为空


def test_smooth_growth_edge():
    """增速 3% 以下、7% 以上就是文档公式，正中间是两者平均，分界两边不跳。"""
    g = s(0.03, 0.0499, 0.05, 0.07)
    n = len(g)
    k = v.classify(g, s(*[0.6] * n), s(*[0.1] * n), 0.05, 0.5, 0.20)
    pb = v.fair_pb(k, s(*[0.12] * n), s(*[0.6] * n), g, 0.10, 0.05, BAND)
    low, high = v.flat(s(0.12), s(0.6), 0.10, s(0))[0], v.steady(s(0.12), s(0.6), 0.10)[0]
    assert pb.tolist() == pytest.approx([low, low + (high - low) * 0.4975, (low + high) / 2, high])


def test_required_roe():
    """反推出来的 ROE 代回公式，正好等于现价；高增长、ROE 到 100% 也不够的、没有 PB 的为空。"""
    k, d = s(v.STEADY, v.HIGH, v.LOW, v.STEADY, v.GROWTH, v.LOW, v.STEADY), s(0.4, 0.8, 0.3, 0.5, 0.2, 0.0, 0.5)
    g, pb = s(0.1, -0.02, 0.0, 0.05, 0.4, 0.0, 0.1), s(2.0, 1.2, 0.6, 1.5, 5.0, 1.0, float("nan"))
    roe = v.required_roe(pb, k, d, g, 0.10, 0.05, BAND)
    assert roe[4:].isna().all()
    assert v.fair_pb(k, roe, d, g, 0.10, 0.05, BAND)[:4].tolist() == pytest.approx([2.0, 1.2, 0.6, 1.5], rel=1e-6)
    roe = v.required_roe(pb, k, d, g, 0.10, 0.05, BAND, 0.08)
    assert v.fair_pb(k, roe, d, g, 0.10, 0.05, BAND, 0.08)[:4].tolist() == pytest.approx([2.0, 1.2, 0.6, 1.5], rel=1e-6)


def test_domain_guards():
    """分母不为正、ROE 或 PB 不为正时给空值，不能翻号或给出荒唐的数。"""
    assert v.start_roe(s(2.5, 0.2), s(0.0, 0.0)).isna().tolist() == [True, False]
    assert v.hold_years(s(1.0, 1.0, -1.0), s(-3.0, -2.0, 0.2), s(0.0, 0.0, 0.5), 0.1).isna().all()
    # 再投资回报率为 0：等于它趋近 0 时的值
    zero, tiny = (v.steady(s(0.15), s(0.4), 0.1, reinvest=q).iloc[0] for q in (0.0, 1e-9))
    assert zero == pytest.approx(tiny)
    # 要求回报率低到分母不为正
    assert v.flat(s(0.15), s(0.0), 0.02, s(0.0)).isna().all()
    assert v.steady(s(0.15), s(0.4), 0.02).isna().all()
