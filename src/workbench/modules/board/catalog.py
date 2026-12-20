"""看板分页的面板清单：标题、说明、口径与读图、默认时间窗、用到的序列（写进 charts.json）。

文字取自旧看板 A股看板.html（2026-12-18 版），图表的画法在前端 frontend/src/board/ 里按旧看板移植。
面板 ID 沿用旧看板（m1 五年之锚、n0 ERP、so1 风格赔率…），方便对照。
kind：summary 今日摘要 / chart 图表 / table 表格 / head 分组标题 / cards 摘要卡。
"""

from __future__ import annotations

from typing import Any

PAGE_LABELS = {
    "board.overview": "总览与大势",
    "board.rotation": "行业轮动",
    "board.style": "风格与大类",
    "board.topic": "行业专题",
}

STARTS_LONG = ["all", "10y", "5y", "1y"]
STARTS_SECTOR = ["all", "1y", "6m", "3m", "1m", "1w"]
STARTS_ODDS = ["all", "5y", "3y", "1y"]


def _p(id_: str, kind: str, title: str, nav: str = "", **kw: Any) -> dict:
    d = {"id": id_, "kind": kind, "title": title, "nav": nav or title}
    d.update(kw)
    return d


def _sector(i: int, name: str) -> dict:
    return _p(
        f"s{i}",
        "chart",
        f"{name} · 均线偏离度",
        name,
        desc="偏离度 >0 表示收盘价高于 20 日均线（对数口径）；柱越长说明偏离越极端。",
        series=[f"sector.{i}.lnP", f"sector.{i}.lnE", f"sector.{i}.dev"],
        unit="对数价格 / %",
        ref_lines=[{"value": 15, "label": "偏离 +15%"}, {"value": -15, "label": "偏离 −15%"}],
        starts=STARTS_SECTOR,
        default_start="all",
        half=True,
    )


_PANELS: dict[str, list[dict]] = {
    "board.overview": [
        _p("summary", "summary", "今日摘要"),
        _p(
            "n0",
            "chart",
            "A股风险溢价（ERP）",
            "风险溢价 ERP",
            note="左轴万得全A收盘；右轴 A股ERP 为逆向刻度——线越高 = ERP 越低 = 权益资产越贵，"
            "与 Wind 版式一致。ERP 口径（2026-11-24 更新）：A股ERP = 100 / 沪深两市滚动市盈率(TTM)"
            " − 10年期国债收益率。水平虚线为全历史均值 ±1σ / ±2σ（ERP 越高 = 权益越便宜 = 赔率越高）。",
            series=["macro.A股风险指数.*"],
            unit="点 / %",
            starts=STARTS_LONG,
            default_start="all",
        ),
        _p(
            "n3",
            "chart",
            "剩余流动性与股市房市",
            "剩余流动性",
            desc="剩余流动性（M2同比 − GDP当季同比，左轴%，季）与商品房销售额累计同比（右轴%）对照万得全A；"
            "左侧双轴 8 等分对齐。",
            series=["macro.剩余流动性与股市房市.*"],
            unit="% / 点",
            starts=STARTS_LONG,
            default_start="all",
        ),
        _p(
            "m1",
            "chart",
            "万得全A · 五年之锚",
            "五年之锚",
            desc="MA1250（约 5 年均线）±20% 包络带；收盘价运行于包络内的位置即长周期估值锚。",
            series=["anchor.close", "anchor.ma1250", "anchor.upper", "anchor.lower"],
            unit="点",
            ymodes=[["price", "价格"], ["log", "对数"], ["pct", "相对锚 %"]],
            starts=STARTS_LONG,
            default_start="all",
            size="tall",
        ),
        _p(
            "m2",
            "chart",
            "日线 RSI 14",
            "日线 RSI",
            desc="Wilder 平滑；≥70 牛市强势区（红带），≤30 熊市弱势区（绿带）。",
            series=["rsi_d.rsi"],
            ref_lines=[{"value": 70, "label": "70 牛市"}, {"value": 30, "label": "30 熊市"}],
            starts=STARTS_LONG,
            default_start="all",
            half=True,
        ),
        _p(
            "m3",
            "chart",
            "周线 RSI 14",
            "周线 RSI",
            desc="周五重采样后计算；用于过滤日线噪音，确认中周期趋势位置。",
            series=["rsi_w.rsi"],
            ref_lines=[{"value": 70, "label": "70 牛市"}, {"value": 30, "label": "30 熊市"}],
            starts=STARTS_LONG,
            default_start="all",
            half=True,
        ),
        _p(
            "m4",
            "chart",
            "偏股型基金指数 · 三年滚动年化",
            "偏股基金 · 3年年化",
            desc="885001.WI；上栏基金指数、下栏滚动年化分栏显示（消除双轴叠线）；>30% 泡沫段（红带）、"
            "<-10% 抄底区（绿带），两栏十字光标联动。",
            series=["fund.close", "fund.rolling3y"],
            ref_lines=[{"value": 30, "label": "泡沫 30"}, {"value": -10, "label": "抄底 −10"}],
            ymodes=[["price", "价格"], ["log", "对数"], ["rollonly", "仅年化"]],
            starts=STARTS_LONG,
            default_start="all",
            size="xltall",
        ),
    ],
    "board.rotation": [
        _p(
            "m5",
            "table",
            "行业偏离度（LOGBIAS）监测",
            "行业偏离度",
            desc="LOGBIAS = (LN(CLOSE) − LN(EMA20)) × 100；≥15 过热、>5 主线、≤−5 止损。窗口随 Wind 刷新滚动。",
            series=["logbias.*"],
        ),
        _p(
            "sectors",
            "head",
            "板块均线偏离度",
            desc="收盘价与 EMA20 的对数偏离度（引擎现算，右轴 %）：灰柱按幅度分档加深，|偏离度| ≥ 15% 红/绿高亮，"
            "0 轴虚线为多空分界。",
            note="三个指标由引擎按原表公式现算：收盘价对数价格 = LN(close)、ln(ema20) = LN(EMA20)、"
            "均线偏离度 = 两者之差（右轴 ×100 显示为 %）——只需 Wind 自动更新 close 与 EMA20，运行刷新程序后"
            "全部指标与图表自动更新，不依赖表内计算列。右轴红 / 绿参考带同阈值。",
        ),
        *(
            _sector(i, n)
            for i, n in enumerate(["通信设备", "科创半导体材料设备", "科创创业50", "科创芯片", "中证白酒"])
        ),
    ],
    "board.style": [
        _p(
            "macro",
            "head",
            "风险与宏观 · 大类资产",
            desc="数据取自 Wind EDB 宏观表。月度 / 季度宏观值按发布日更新（空值断点直连）。",
        ),
        _p(
            "n1",
            "chart",
            "A股风格比价",
            "风格比价",
            desc="相对万得全A的比值衡量风格强弱：沪深300/全A = 价值，创业板指/全A = 成长，中证2000/全A = 微盘。"
            "默认归一化（Base=100）：以当前视窗起点为基准重算相对强弱，切起点自动重定基。",
            series=["macro.A股风格.*"],
            ymodes=[["norm", "归一化 Base=100"], ["raw", "原始比值"]],
            starts=STARTS_LONG,
            default_start="all",
        ),
        _p(
            "so1",
            "chart",
            "风格赔率模型：国证成长 vs 国证价值",
            "赔率 · 成长/价值",
            desc="长周期均衡风格锚（399370.SZ vs 399371.SZ）。",
            note="上栏：40日收益差（成长−价值）与 MA242、全样本 P90/P10；下栏：成长/价值比值 RSI14 与 MA242。"
            "读图：40日差 >P90 且 RSI14>70 为成长过热/高拥挤；<P10 且 RSI14<30 为成长超跌/高赔率。"
            "P90/P10、MA242、RSI14 均为全样本预计算，切时间窗口只缩放显示区间，不按视窗重算。",
            series=["style_odds.g1.*"],
            starts=STARTS_ODDS,
            default_start="5y",
            half=True,
            size="xltall",
        ),
        _p(
            "so2",
            "chart",
            "风格赔率模型：科创创业50 vs 中证红利全收益",
            "赔率 · 双创/红利",
            desc="高弹性哑铃实战锚（931643.CSI vs H00922.CSI）。",
            note="上栏：40日收益差（双创−红利）与 MA242、全样本 P90/P10；下栏：比值 RSI14 与 MA242。"
            "读图：40日差 >P90 且 RSI14>70 为双创过热/高拥挤；<P10 且 RSI14<30 为双创超跌/高赔率。"
            "P90/P10、MA242、RSI14 均为全样本预计算，切时间窗口只缩放显示区间，不按视窗重算。",
            series=["style_odds.g2.*"],
            starts=STARTS_ODDS,
            default_start="5y",
            half=True,
            size="xltall",
        ),
        _p(
            "n2",
            "chart",
            "中国大类资产价格走势：房 · 股 · 债",
            "房 · 股 · 债",
            desc="房市（70城新房 / 二手房价格同比，右轴%，月度）、股市（万得全A，左轴点）、债市（30年国债期货，"
            "右外轴元）三资产对照；三轴 8 等分对齐。",
            series=["macro.中国大类资产价格走势.*"],
            starts=STARTS_LONG,
            default_start="all",
        ),
        _p(
            "n4",
            "chart",
            "黄金与美债实际利率",
            "黄金 · 美债利率",
            desc="COMEX黄金（左轴，美元/盎司）与美债10Y实际收益率（右轴，%）——实际利率上行压制金价，"
            "两者背离即黄金的避险/信用溢价。",
            series=["macro.黄金与美债实际利率.*"],
            ymodes=[["inv", "利率倒置"], ["raw", "原向"]],
            starts=STARTS_LONG,
            default_start="all",
        ),
        _p(
            "n5",
            "chart",
            "红利资产择时（股债收益差）",
            "红利择时",
            desc="股债收益差 = 10Y国债收益率 − 中证红利股息率（近 12 个月滚动，左轴%）；以扩张窗口均值 ±1σ / ±2σ"
            " 构建概率通道——收益差越深入 −2σ 通道下沿，红利资产越便宜。灰色面积为中证红利全收益指数（右轴，点）。",
            series=["dividend.*"],
            starts=STARTS_LONG,
            default_start="all",
        ),
    ],
    "board.topic": [
        _p(
            "liq",
            "head",
            "白酒行业看板",
            desc="数据取自 Wind「白酒行业看板」数据表：盈利预测（Wind 一致预期）、申万白酒Ⅱ PE(TTM) 季节性、"
            "飞天茅台批价/出厂价与相对市盈率、白酒行情刻舟求剑（2024.01.02 对标 2012.03.01，交易日对交易日）。",
        ),
        _p("lqs", "cards", "白酒摘要"),
        _p(
            "lqt",
            "table",
            "白酒行业盈利预测表",
            "盈利预测",
            desc="归母净利润为 Wind 一致预期（26E / 27E）；PE 估值按 27E 计算；稳态利润为估算中枢；"
            "分红率/额与股息率为 26E 口径。",
        ),
        _p(
            "lq1",
            "chart",
            "白酒行业市盈率 · 季节性",
            "PE 季节性",
            desc="申万白酒Ⅱ(801125.SI) PE(TTM) 按年叠画，横轴为 1月1日 → 12月31日。",
            series=["liquor.pe.pe"],
            ref_lines=[{"value": 18, "label": "18x 底部阈值"}, {"value": 25, "label": "25x 高估阈值"}],
        ),
        _p(
            "lq2",
            "chart",
            "飞天茅台批价/出厂价 与 茅台相对市盈率",
            "茅台批价",
            desc="批价/出厂价比值（左轴）衡量渠道利润厚度；贵州茅台PE/沪深300市盈率（右轴）衡量茅台相对估值。",
            series=["liquor.maotai.ratio", "liquor.maotai.relpe"],
        ),
        _p(
            "lq3",
            "chart",
            "白酒行情刻舟求剑",
            "刻舟求剑",
            desc="对标起点 2012.03.01 ↔ 2024 年首个交易日，交易日对交易日对齐：左轴为上一轮周期（白酒-2012~2016），"
            "右轴为本轮（白酒-2024~今）。",
            series=["liquor.boat.left", "liquor.pe.close"],
        ),
        _p(
            "hogh",
            "head",
            "猪周期",
            desc="能繁母猪存栏同比（倒置刻度 + 前移指引）对照猪肉 CPI 同比：存栏收缩领先于猪价上行，"
            "月频数据、未更新月份按缺失处理。",
        ),
        _p(
            "hog",
            "chart",
            "猪肉 CPI 同比 vs 能繁母猪存栏同比",
            "猪周期",
            series=["hog.cpi", "hog.sow"],
            leads=[6, 9, 10, 12],
        ),
    ],
}


def panels(page: str) -> list[dict]:
    return [dict(p) for p in _PANELS[page]]
