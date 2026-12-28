"""看板分页的面板清单：标题、说明、口径与读图、默认时间窗、用到的序列（写进 charts.json）。

文字取自旧看板 A股看板.html（2026-12-28 版），图表的画法在前端 frontend/src/board/ 里按旧看板移植。
这里只按数据分页列面板；看板页的五个页签怎么排在前端 frontend/src/board/layout.ts。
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
    "board.chips": "筹码与周期",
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
            ymodes=[["all", "全历史"], ["roll", "3年滚动"]],
            ylabel="通道",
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
            desc="股债收益差 = 中证红利股息率（近 12 个月滚动）− 10Y国债收益率（左轴%）；以扩张窗口均值 ±1σ / ±2σ"
            " 构建概率通道——收益差越深入 +2σ 通道上沿，红利资产相对债券越便宜。灰色面积为中证红利全收益指数（右轴，点）。虚线 3.0%、3.8% 为东吴证券给出的 2023–2025 年参考区间。",
            series=["dividend.*"],
            starts=STARTS_LONG,
            default_start="all",
        ),
    ],
    "board.chips": [
        _p("c0", "custom", "A股投资体系监控表", "监控表"),
        _p("p0", "custom", "参考仓位", desc="越便宜仓位越高，越贵仓位越低；产品下限 60%。", note="每个指标先换算成 0–100 的估值分，再按权重合成。换算点和权重在 engine.py 的 POS_RULES 里修改。换算点参考了历史表现，所以成绩单比真实使用时会好看一些。独立次数：间隔超过 120 天才算新的一次。"),
        _p("p2", "custom", "极度防御策略", "极度防御", desc="偏股型基金的仓位不能低于 60%。三因素全部不利时，降仓空间用完，就改换持仓：只持有名单里的央企和龙头大票。", note="名单由你指定，在 database01.xlsx「参数设置」表增删。涨跌幅为前复权区间涨跌幅，来自同花顺 iFinD，等权平均。"),
        _p("p1", "chart", "估值分与万得全A", "估值分", desc="估值分直接对应参考仓位。历史上低于 20 出现在牛市顶部附近，高于 80 出现在底部区域。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", size="tall"),
        _p("d0", "custom", "三因素判定", desc="几个利好，决定有没有趋势性行情。", note="风险溢价看摆动方向：上次触及便宜极后向昂贵一侧走为好，反之为坏；它和“仓位”里的估值高低是两回事。流动性看 M1、社融的 6 个月方向，盈利只看 BCI 利润前瞻（3 个月均值）的 6 个月方向；PPI 看趋势，见顶回落是利润走弱的前瞻，只作提示、不计票，数据按发布后 20 天计入。"),
        _p("c1", "custom", "组合成绩单与触发条件", "组合与触发", desc="估值分 60 以上算便宜。三因素 2 个以上利好为方向向上，1 个为没有趋势，0 个为三项不利。"),
        _p("g0", "custom", "资金行为与对应风格", "资金与风格", desc="偏好与历史例子取自 PPT 第7、18、26页。", note="持股变化来自季报前十大流通股东，阈值 ±1%；不等于资金净流入。两融看 60 日余额变动，阈值 ±3%。"),
        _p("k18", "custom", "数据来源与更新状态", "数据状态", desc="每条数据从哪里来、更新到哪天、需不需要你处理。"),
        _p("k19", "custom", "判断记录", desc="每次生成看板自动记下当天的判断，以后可以回头检验对不对。同一个数据日只保留最后一次。"),
        _p("h1", "head", "走到第几段", desc="把大势细化成八个小周期，每一段对应不同的做法。"),
        _p("k0", "custom", "牛熊八段罗盘", "八段罗盘", desc="升估值 I–IV，杀估值 V–VIII。得分 = 满足的条件数 ÷ 有数据的条件数，点任一段查看依据。每个条件都标了数据来源和日期，点来源可跳到对应图表。", note="条件来自 PPT 第28–36页，量化阈值在检验前设定，没有为提高命中率反复调整。月度数据按月末后 20 天才可用，季报持仓按法定披露截止日后才可用。要改结论：在 database01.xlsx「八段论标注」表 B2 填 I–VIII，人工结论优先。"),
        _p("k1", "chart", "万得全A · 牛熊八段复盘", "八段复盘", desc="底色为标注阶段：红系为升估值，蓝系为杀估值，越深越靠后。下方对照引擎当时的首选。", note="标注是根据万得全A 拐点和 PPT 第18页起草的初稿，全部待你确认，可在「八段论标注」表直接修改起止日。PPT 第10页的高点 2026-05-10 是周日且用同花顺全A，这里用万得全A 的 2026-05-13。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", ymodes=[["all", "全部"], ["2008–2012", "2008–2012"], ["2012–2016", "2012–2016"], ["2018–2024", "2018–2024"], ["2024–", "2024–"]], ylabel="周期", size="tall"),
        _p("k2", "chart", "三因素：风险溢价 · 流动性 · 盈利", "三因素", note="两项利好大概率上升，两项不利缺乏上涨动力，三项不利趋势下跌（PPT 第21页）。引擎口径：ERP 看 3 年滚动 z 值上次触及哪一极（|z|≥1.6）、正摆向哪边；流动性看 M1 与社融增速的 6 个月方向；盈利看 BCI 利润前瞻的 6 个月方向。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", size="tall"),
        _p("h2", "head", "谁在买：五大部门", desc="五大部门的钱通过不同机构进出股市，每类资金的偏好不同，留下来的主力决定风格。"),
        _p("k3", "custom", "五部门资金表", "五部门资金", desc="红=资金流入或条件改善，蓝=流出或收紧。变化窗口：日频 60 个交易日，月频 3 个月，季频 1 季。", note="扩散度 =（占比上升家数 − 下降家数）÷ 固定样本数，来自前十大流通股东，不等于资金净流入。北向每日净买入自 2024-08 起不再公布，外资改用 QFII/RQFII 与持股变化观察。"),
        _p("k4", "chart", "央行：M1−M2 与社融", "M1−M2 与社融", desc="PPT 观点：社融、M1 见顶领先股市约 8 个月。", note="M1 自 2024-01 起为新口径；社融同比在 2016-12 与 2017-01 之间有口径变化，虚线两侧不直接比较。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", half=True, size="tall"),
        _p("k5", "chart", "先银行，后资产", "先银行后资产", desc="钱先淤积在银行间压低利率，再外溢到资产价格。", note="超储率为全部金融机构口径，超额备付金率为商业银行口径，定义不同，分开画线。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", half=True, size="tall"),
        _p("k6", "chart", "金融机构：两融与新基金", "两融·新基金", desc="两者同处高位，对应场外资金入场高潮（IV）。", note="新成立基金按成立日加总。2026-12-26 起改用 Wind 口径，与此前 iFinD 口径相关 0.98；Wind 口径未计入 2018-07 的战略配售基金。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", half=True, size="tall"),
        _p("k7", "chart", "居民：开户与存款搬家", "开户与存款", desc="存款 ÷ 市值越高，潜在弹药越多，但不等于已经入市。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", half=True, size="tall"),
        _p("k8", "chart", "企业与筹码供给", "筹码供给", desc="减持与 IPO 都会增加筹码供给。", note="来源为“高管增减持市场统计”，只含内部人，不等于全部产业资本。2012-12 至 2013-12 的 IPO 为 0，是发行暂停。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", half=True, size="tall"),
        _p("k10", "chart", "企业盈利：利润前瞻与 PPI", "盈利", desc="BCI 利润前瞻用来判定盈利方向；PPI 看趋势，见顶回落预示利润走弱。", note="不用 GDP 平减指数，因为该序列有基期切换断点。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", half=True, size="tall"),
        _p("h3", "head", "判断阶段的资金证据", desc="两融、开户、新基金、增减持和推动效率。"),
        _p("k9", "chart", "衰减性：资金推动效率", "推动效率", desc="换手很高而涨幅变小，说明推动力在衰减。", note="月换手率 = 当月总成交额 ÷ 沪深总市值，自算。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", size="tall"),
        _p("k12", "chart", "资金性质：谁在加仓", "资金性质", desc="红=增持家数多于减持，蓝=相反。按季度，来自前十大流通股东。", note="扩散度阈值 0.3 个百分点；固定样本为各季都有数据的公司。样本取当前市值 ≥200 亿的公司，历史上偏向后来涨大的股票；Q4 缺口较多。南向只有 4 个季末，不画趋势。", starts=["all", "3y", "1y"], default_start="all", size="huge"),
        _p("k13", "custom", "行业资金属性", "行业资金属性", desc="按申万一级行业总市值从大到小排列。+增持家数 / −减持家数，点行业看个股，点“总市值”或“边际合计”切换排序。", note="来源：财务工作台筹码主表（只读同步），样本为市值 ≥200 亿的公司。总市值是全行业口径，取自同花顺 iFinD，不随 Excel 刷新。这里用申万一级行业，与行业偏离度用的主题指数不是同一套分类。"),
        _p("h4", "head", "海外资金传导", desc="美元与美债 → 中美利差与人民币 → 持汇还是结汇 → 外汇占款 → 边际资金。"),
        _p("k11", "custom", "海外传导链", "海外传导链", desc="顺风、逆风都是对 A股（尤其成长）而言。", note="四个信号的定义取自东吴证券风格研判理论，状态由引擎按最新数据判定。"),
        _p("k14", "chart", "利差、汇率与持汇收益", "利差与汇率", desc="持汇综合收益 = 中美利差 − 近 12 个月人民币升值幅度。", note="用 10 年期利差近似，企业实际多持短期限，因此只看方向。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", half=True, size="tall"),
        _p("k15", "chart", "结汇与外汇占款", "结汇与占款", desc="企业结汇加快、外汇占款增加，可跨境资金的水位上升。", note="净结汇率 = 近 6 个月代客结售汇顺差 ÷ 同期货物贸易结汇金额，只看方向。2026-12-26 起分母由“货物贸易收付差额”改为“货物贸易结汇金额”，水平约为原来的一半，不能与此前截图或东吴文档的数字直接比较。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", half=True, size="tall"),
        _p("k16", "chart", "纳指与美债 10Y", "纳指与美债", desc="相关为正：增长主导，股债收益率同涨；为负：利率压制估值。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", half=True, size="tall"),
        _p("k17", "chart", "美债见顶后的纳指", "美债见顶", desc="以美债 10Y 高点为第 0 日对齐。只有三次样本，不能当规律。", note="2026 年高点按现有数据取最高值，若再创新高会自动更新。康波周期（PPT 第5页）没有可日更的指标，只在知识结构文档中作背景。", half=True),
        _p("h5", "head", "风格结论", desc="以资金为基础，看谁在给股票定价。"),
        _p("f0", "custom", "当前风格", desc="先看定价权在谁手里：有明确产业趋势时在公募，没有时看美债 10Y，由外资决定。", note="产业趋势成立时按主线所在行业定风格（科技为成长）。不成立时看美债：下行偏成长，上行偏价值；美债持平时看哪类资金在加仓。美债窗口 120 个交易日，±0.1 个百分点以内算持平。主题归类可在 database01.xlsx「参数设置」表修改。改结论：在「风格复盘标注」表 B2 填写。"),
        _p("f1", "chart", "主线识别", note="前五行业中至少 3 个同属一类，且与上季前五至少重合 2 个，才算有明确主线。超额收益相对万得全A。行业指数为月均值时，用季末月均值比较，万得全A 同口径。行业大类可在 database01.xlsx「参数设置」表修改；各类行业数不同（科技 6 个，周期 9 个，消费 10 个），科技更难凑满 3 个，这会低估科技主线。", starts=["all", "10y", "5y", "3y", "1y"], default_start="5y", size="tall"),
        _p("f2", "chart", "风格的两个锚", "两个锚", desc="成长看美债与美元，红利看中国 10Y。", note="五个拐点取自东吴证券风格研判理论，月份为原文，具体日期由我取月内代表日。", starts=["all", "10y", "5y", "3y", "1y"], default_start="all", size="huge"),
        _p("f3", "custom", "风格四阶段复盘", "四阶段复盘", desc="PPT 第20页的划分，与实际领涨行业对照。"),
        _p("f4", "chart", "机构拥挤度", "机构拥挤度", desc="公募、ETF 重仓（占总股本 ≥1%）的公司，分布在哪一类。", note="只统计家数，不加权市值。样本为当前市值 ≥200 亿的公司。", size="tall"),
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
