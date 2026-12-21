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
    price: float | None, eps: float | None, eps_ccy: str, hkdcny: float | None, fx_date: str | None,
    price_ccy: str = "HKD",
) -> dict[str, Any]:
    """港股股价（或目标价）对 EPS 的 PE：币种不同时先把 EPS 换成股价币种再相除，返回换算过程。

    price_ccy 为 CNY 表示人民币柜台（8xxxx.HK），人民币 EPS 直接相除，不乘汇率。
    eps_hkd 字段是“股价币种下的 EPS”（人民币柜台时就是人民币 EPS）。reason 说明 PE 为什么为空。
    """
    out: dict[str, Any] = {"pe": None, "eps_hkd": None, "process": "", "reason": ""}
    if price is None or eps is None:
        out["process"] = out["reason"] = "缺股价或 EPS，不计算"
        return out
    if eps_ccy == price_ccy:
        eps_px = eps
        unit = "元" if price_ccy == "CNY" else "港元"
        why = "人民币柜台股价与 EPS 同为人民币" if price_ccy == "CNY" else "财报以港元披露"
        out["process"] = f"EPS {eps:.4f} {unit}（{why}，不换算）"
    elif eps_ccy == "CNY" and price_ccy == "HKD":
        if not hkdcny:
            out["process"] = out["reason"] = "缺 HKD/CNY 汇率，不计算"
            return out
        eps_px = eps / hkdcny
        out["process"] = (
            f"EPS_HKD = {eps:.4f} 元 ÷ {hkdcny:.4f}（HKD/CNY，{fx_date or '日期未知'}）= {eps_px:.4f} 港元"
        )
    elif eps_ccy == "HKD" and price_ccy == "CNY":
        if not hkdcny:
            out["process"] = out["reason"] = "缺 HKD/CNY 汇率，不计算"
            return out
        eps_px = eps * hkdcny
        out["process"] = f"EPS = {eps:.4f} 港元 × {hkdcny:.4f}（HKD/CNY，{fx_date or '日期未知'}）= {eps_px:.4f} 元"
    else:
        out["process"] = out["reason"] = f"不支持 {eps_ccy} EPS 对 {price_ccy} 股价，不计算"
        return out
    out["eps_hkd"] = eps_px
    if eps_px <= 0:
        out["process"] += "；EPS 非正，PE 不适用"
        out["reason"] = f"预测 EPS 为 {eps_px:.4f}（非正），PE 不适用"
        return out
    if price <= 0:
        out["process"] += "；股价不合法，不计算"
        out["reason"] = "股价不合法，不计算"
        return out
    out["pe"] = price / eps_px
    out["process"] += f"；PE = {price:.3f} ÷ {eps_px:.4f} = {out['pe']:.1f} 倍"
    return out


# ---------------------------------------------------------------- 统一投资语言（评级 ↔ 空间）
BUY_MIN = 0.15  # 空间 ≥ +15% 对应 Buy
SELL_MAX = -0.10  # 空间 < −10% 对应 Sell
NEAR_TARGET = 0.05  # Buy / Hold 剩余空间 ≤ 5% 记“接近或超过目标价”


def implied_rating(up: float | None, buy_min: float = BUY_MIN, sell_max: float = SELL_MAX) -> str:
    """按统一投资语言由空间推出的评级：≥ buy_min 为 Buy，< sell_max 为 Sell，其余 Hold；没有空间返回空串。"""
    if up is None:
        return ""
    if up >= buy_min:
        return "Buy"
    if up < sell_max:
        return "Sell"
    return "Hold"


def rating_signal(rating: str | None, up: float | None, buy_min: float = BUY_MIN,
                  sell_max: float = SELL_MAX) -> dict[str, Any]:
    """评级与当前空间的轻量偏离提示（只提示，不改评级）：

    - implied：按空间推出的评级；
    - deviation：评级与 implied 不一致时的一句话，如“给 Buy，但空间只剩 +8.0%（< +15%）”；
    - near_target：Buy / Hold 的剩余空间 ≤ 5%（含已超过目标价）。
    """
    imp = implied_rating(up, buy_min, sell_max)
    out: dict[str, Any] = {"implied": imp, "deviation": "", "near_target": False}
    if up is None or rating not in ("Buy", "Hold", "Sell"):
        return out
    pct = f"{up * 100:+.1f}%"
    if rating in ("Buy", "Hold") and up <= NEAR_TARGET:
        out["near_target"] = True
    if imp and imp != rating:
        if rating == "Buy":
            out["deviation"] = f"给 Buy，但空间只剩 {pct}（< {buy_min * 100:+.0f}%）"
        elif rating == "Sell":
            out["deviation"] = f"给 Sell，但空间 {pct}（≥ {sell_max * 100:+.0f}%）"
        elif imp == "Buy":
            out["deviation"] = f"给 Hold，空间已到 {pct}（≥ {buy_min * 100:+.0f}%），可复核是否上调"
        else:
            out["deviation"] = f"给 Hold，空间已是 {pct}（< {sell_max * 100:+.0f}%），可复核是否下调"
    return out
