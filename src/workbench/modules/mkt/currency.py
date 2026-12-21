"""币种与估值规则（技术设计 6.7，PRD v1.3.1）：个股页、评级表、筛选结果共用，前端不自己算。

- 价格、财报、目标价各自带币种；跨币种比较一律按当日汇率换算，写明币种和汇率日期；
- 汇率方向统一为“1 外币兑多少人民币”（HKD/CNY ≈ 0.9）；
- 港股 EPS 多以人民币披露：EPS_HKD = EPS_CNY ÷ (HKD/CNY)，再与港元股价或目标价相除；
- A+H 公司的评级和目标价挂在哪个代码，空间就只按那个代码的现价算，不把 A 股目标价换算成港币去比 H 股；
- 目标价为区间时空间按中值算；没有现价或汇率时空间为空（页面显示“-”）。
"""

from __future__ import annotations

from typing import Any


def price_currency(code: str | None) -> str | None:
    if not code:
        return None
    from workbench.modules.mkt.codes import CodeError, parse

    try:
        return parse(code).currency
    except CodeError:
        return "HKD" if code.upper().endswith(".HK") else "CNY"


def to_cny_rate(ccy: str, fx: dict[str, float]) -> float | None:
    """1 单位 ccy 兑多少人民币。fx 形如 {"HKD/CNY": 0.91, "USD/CNY": 7.1}。"""
    if ccy == "CNY":
        return 1.0
    return fx.get(f"{ccy}/CNY")


def convert(amount: float | None, src: str, dst: str, fx: dict[str, float]) -> float | None:
    if amount is None:
        return None
    if src == dst:
        return amount
    a, b = to_cny_rate(src, fx), to_cny_rate(dst, fx)
    if not a or not b:
        return None
    return amount * a / b


def upside(
    target_mid: float | None,
    target_ccy: str | None,
    price: float | None,
    price_ccy: str | None,
    is_range: bool = False,
) -> tuple[float | None, str]:
    """距目标价空间 = 目标价 ÷ 现价 − 1，只在两边币种相同时算。"""
    if price is None:
        return None, "没有现价"
    if target_mid is None:
        return None, "没有目标价"
    if target_ccy and price_ccy and target_ccy != price_ccy:
        return None, f"目标价 {target_ccy} 与现价 {price_ccy} 币种不同，不计算"
    if price <= 0:
        return None, "现价不合法"
    return target_mid / price - 1, ("区间目标价按中值" if is_range else "")


def anchor_note(rating_code: str | None, page_code: str | None) -> str:
    """A+H：评级挂在另一个代码上时的提示。"""
    if not rating_code or not page_code or rating_code == page_code:
        return ""
    return f"目标价挂在{'A 股' if not rating_code.endswith('.HK') else '港股'}（{rating_code}），空间按该代码现价计算"


def hk_pe(
    price_hkd: float | None, eps: float | None, eps_ccy: str, hkdcny: float | None, fx_date: str | None
) -> dict[str, Any]:
    """港元股价（或港元目标价）对人民币 EPS 的 PE：先把 EPS 换成港元再相除，返回换算过程。"""
    out: dict[str, Any] = {"pe": None, "eps_hkd": None, "process": ""}
    if price_hkd is None or eps is None:
        out["process"] = "缺股价或 EPS，不计算"
        return out
    if eps_ccy == "HKD":
        eps_hkd = eps
        out["process"] = f"EPS {eps:.4f} 港元（财报以港元披露，不换算）"
    else:
        if not hkdcny:
            out["process"] = "缺 HKD/CNY 汇率，不计算"
            return out
        eps_hkd = eps / hkdcny
        out["process"] = (
            f"EPS_HKD = {eps:.4f} 元 ÷ {hkdcny:.4f}（HKD/CNY，{fx_date or '日期未知'}）= {eps_hkd:.4f} 港元"
        )
    out["eps_hkd"] = eps_hkd
    if eps_hkd <= 0:
        out["process"] += "；EPS 非正，PE 不适用"
        return out
    out["pe"] = price_hkd / eps_hkd
    out["process"] += f"；PE = {price_hkd:.3f} ÷ {eps_hkd:.4f} = {out['pe']:.1f} 倍"
    return out
