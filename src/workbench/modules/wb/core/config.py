"""参数与指标字典。

参数保存在 配置/参数设置.xlsx（人可直接编辑）；文件不存在时按下面的默认值生成。
读取时以文件为准，文件里缺的参数用默认值补齐。
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.worksheet.datavalidation import DataValidation

from . import paths

# ---------------------------------------------------------------- 参数默认值
# (分组, 键, 默认值, 中文名, 说明)
PARAM_DEFAULTS = [
    ("DCF反算", "N", 7, "过渡年数 N（E3→L）", "E3 之后等比过渡到终局 L 的年数；与邹佩轩模板一致取 7（2028→2035）"),
    ("DCF反算", "t1_auto", "是", "按实际剩余时间折现", "是 = E1 按行情日到当年年底的实际年数折现；否 = 用下面的 t1"),
    ("DCF反算", "t1", 1, "首期折现期 t1（年）", "上一项填“否”时才用；1 = 以基准年末为基点（与邹佩轩模板一致）"),
    ("DCF反算", "g", 0.0, "永续增长率 g", "稳态期增长率，默认 0"),
    ("DCF反算", "r_low", 0.08, "折现率-低", "稳定、壁垒高的公司"),
    ("DCF反算", "r_mid", 0.10, "折现率-中（基准）", "其余公司，含银行、非银金融和年报不足的"),
    ("DCF反算", "r_high", 0.12, "折现率-高", "有过亏损或盈利大起大落的公司"),
    ("DCF反算", "rate_auto", "是", "按稳定性分折现率", "是 = 叙事类型、兑现型按每家公司适用的折现率判断；否 = 一律用折现率-中"),
    ("DCF反算", "rate_years", 5, "稳定性统计年数", "最近 N 个年报的 ROE（归母净利 ÷ 年初年末平均净资产），不足 N−1 年的用折现率-中"),
    ("DCF反算", "rate_low_roe", 0.10, "低档：最差一年 ROE 下限", "每年 ROE 都不低于该值，且波动达标，用折现率-低"),
    ("DCF反算", "rate_low_cv", 0.25, "低档：ROE 波动上限", "波动 = ROE 标准差 ÷ ROE 中位数"),
    ("DCF反算", "rate_high_cv", 0.60, "高档：ROE 波动下限", "波动超过该值，或任一年亏损、净资产为负，用折现率-高"),
    ("DCF反算", "base_year", "自动", "基准年 E0", "“自动”= 5月及以后取上一年，1-4月取前年（年报尚未出齐）；也可填具体年份如 2025"),
    ("DCF反算", "e_haircut", 1.0, "一致预期统一折扣", "1 = 不打折；半导体案例用 0.8（E×80%）"),
    ("叙事分档", "nt_0", 0.6, "下滑叙事 下限（L/E3）", "L/E3 < 0.6 = 衰退叙事"),
    ("叙事分档", "nt_1", 0.9, "平台叙事 下限", "0.6–0.9 = 下滑叙事"),
    ("叙事分档", "nt_2", 1.2, "温和成长 下限", "0.9–1.2 = 平台叙事（兑现型主要来源）"),
    ("叙事分档", "nt_3", 2.0, "长坡厚雪 下限", "1.2–2 = 温和成长"),
    ("叙事分档", "nt_4", 4.0, "极限叙事 下限", "2–4 = 长坡厚雪；≥4 = 极限叙事"),
    ("兑现型-模板规则", "tpl_pe_min", 8, "动态PE 下限", "邹佩轩模板原规则"),
    ("兑现型-模板规则", "tpl_pe_max", 20, "动态PE 上限", ""),
    ("兑现型-模板规则", "tpl_le3_min", 0.8, "L/E3 下限", ""),
    ("兑现型-模板规则", "tpl_le3_max", 1.3, "L/E3 上限", ""),
    ("兑现型-模板规则", "tpl_e1e0_min", 0.95, "E1/E0 下限", "当年预期不低于上年实际的 95%"),
    ("兑现型-模板规则", "tpl_div_max", 0.15, "分歧度上限（E3 σ/均值）", "无数据不作要求"),
    ("兑现型-我的规则", "my_le3_min", 0.8, "L/E3 下限", "按基准折现率"),
    ("兑现型-我的规则", "my_le3_max", 1.2, "L/E3 上限", ""),
    ("兑现型-我的规则", "my_years", 5, "兑现率统计年数", "取最近 N 个完整年度"),
    ("兑现型-我的规则", "my_min_years", 3, "兑现率最少样本年数", "少于此年数不参与判断"),
    ("兑现型-我的规则", "my_real_med_min", 0.9, "兑现率中位数 下限", "兑现率 = 全年实际归母净利 ÷ 当年Q1末一致预期"),
    ("兑现型-我的规则", "my_real_worst_min", 0.7, "最差年兑现率 下限", ""),
    ("兑现型-我的规则", "my_vol_max", 0.30, "业绩波动率 上限", "近年归母净利对数增速的标准差"),
    ("兑现型-我的规则", "my_vol_years", 6, "波动率统计年数", ""),
    ("低估筛选", "pb_max", 1.0, "PB 上限", "PB(MRQ) < 该值记为命中"),
    ("低估筛选", "netcash_min", 0.3, "净现金/总市值 下限", "净现金 = 货币资金 + 交易性金融资产 − 短期借款 − 一年内到期的非流动负债 − 长期借款 − 应付债券；金融行业不计算"),
    ("低估筛选", "fdy_min", 0.04, "预测股息率 下限", "预测股息率 = E1 × 分红率 ÷ 总市值；分红率 = 近12个月派息 ÷ E0，最高 100%"),
    ("低估筛选", "fpe_min", 8, "预测PE 下限", "预测PE = 总市值 ÷ E1（E1>0）；落在 [下限, 上限] 之间记为命中"),
    ("低估筛选", "fpe_max", 15, "预测PE 上限", ""),
    ("通用", "exclude_st", "是", "筛选时剔除ST", "是/否"),
    ("通用", "financial_industries", "银行,非银金融", "金融行业（申万一级）", "这些行业不计算净现金"),
    ("取数", "backfill_from", 2018, "财务数据起始年份", "工作台展示与统计的最早年份"),
    ("PB-ROE选股", "rev_industries", "食品饮料,家用电器,纺织服饰,轻工制造,美容护理,商贸零售,社会服务,农林牧渔",
     "PB-ROE选股-行业（申万一级）", "逗号分隔；填“全部”= 全部申万一级行业（全A）；改了之后需再运行一次 菜单9→e 补齐新增行业的历史数据"),
    ("PB-ROE选股", "rev_mv_min", 200, "总市值下限（亿元）", "调仓日总市值 ≥ 该值才进入样本池"),
    ("PB-ROE选股", "rev_pct_max", 0.30, "双低分位阈值", "PB 与 ROE 都处于自身历史分位 ≤ 该值 = 双低"),
    ("PB-ROE选股", "rev_min_months", 36, "分位最少月数", "计算历史分位所需的最少月度样本，不足不参与"),
    ("PB-ROE选股", "rev_roe_up_min", 0.0, "B组 ROE 回升门槛", "本期 ROE − 上期 ROE 需大于该值才算回升；0.005 = 0.5 个百分点（可过滤噪声）"),
    ("PB-ROE选股", "rev_start_year", 2014, "历史选股起始年份", "从该年 4 月开始列出历次调仓结果"),
    ("PB-ROE选股", "rev_cap_chg", 0.20, "资本变动阈值",
     "近4季外部权益变动=(净资产变化−TTM归母净利)÷4季前净资产；绝对值超过该值且偏离近3年常态超过该值（增发、特别分红、大额回购等）→ 本期及下一调仓期不算双低；填 0 关闭"),
    ("PB-ROE资本周期", "rev_cycle_on", "否", "启用资本周期分组",
     "是/否。是 = B、C 组改按资本周期划分：剔除“仍在扩张”，B=双低+行业出清中，C=其余双低；否 = 仍按 ROE 方向（B回升/C下滑）。"
     "启用前先运行 菜单9→e 补资本周期数据；样本小（如仅消费大市值）时不建议启用，留给扩展到全行业时使用"),
    ("PB-ROE资本周期", "rev_cycle_expand", 0.15, "公司扩张阈值",
     "(固定资产+在建工程)同比增速 > 该值 = 仍在扩张，不算双低"),
    ("PB-ROE资本周期", "rev_cycle_years", 2, "行业出清年数",
     "所在申万二级行业 TTM 资本开支（同口径样本）连续 N 年同比下降 = 出清中"),
    ("PB-ROE资本周期", "rev_cycle_min_firms", 5, "行业最少公司数",
     "二级行业两期都有资本开支数据的公司少于该值时，退回申万一级计算"),
    ("筹码结构", "chip_a_mv_min", 200, "A股市值下限（亿元）", "最近交易日总市值 ≥ 该值的 A 股进入筹码结构样本；改了之后运行 菜单9→f"),
    ("筹码结构", "chip_h_mv_min", 200, "港股通市值下限（亿港元）", "港股通标的（港交所南向名单）中总市值 ≥ 该值的进入样本；A+H 公司按全称合并成一家"),
    ("筹码结构", "chip_quarters", 20, "历史季度数", "前十大流通股东拉取最近 N 个报告期；工作台“筹码查询”显示最近 12 个"),
    ("筹码结构", "chip_dom_min", 0.5, "主导资金最低占比（%）", "保险/公募/ETF/外资/南向 中最高一类占总股本低于该值 → “无明显机构主导”"),
    ("筹码结构", "chip_marg_min", 0.3, "边际资金最低变动（百分点）", "最近一季占比变动绝对值最大的一类低于该值 → “无明显变动”"),
    ("筹码结构", "chip_hk_south_dom", 25, "纯港股南向主导阈值（%）", "纯港股只能观察到南向；南向占已发行股份 ≥ 该值记“南向”主导，否则“境外/港资（推定）”"),
]

BIZ_MODELS = ["科技成长", "新能源与高端制造", "创新药", "品牌消费", "周期资源", "金融", "公用事业/类债"]
BIZ_DEFAULT = [  # 模板中已有的分类
    ("601012.SH", "隆基绿能", "新能源与高端制造"), ("600019.SH", "宝钢股份", "周期资源"),
    ("300308.SZ", "中际旭创", "科技成长"), ("603986.SH", "兆易创新", "科技成长"),
    ("300476.SZ", "胜宏科技", "科技成长"), ("300274.SZ", "阳光电源", "新能源与高端制造"),
    ("300750.SZ", "宁德时代", "新能源与高端制造"), ("600276.SH", "恒瑞医药", "创新药"),
    ("688256.SH", "寒武纪-U", "科技成长"), ("688981.SH", "中芯国际", "科技成长"),
    ("002475.SZ", "立讯精密", "科技成长"), ("600519.SH", "贵州茅台", "品牌消费"),
    ("601138.SH", "工业富联", "科技成长"), ("002594.SZ", "比亚迪", "新能源与高端制造"),
    ("688235.SH", "百济神州", "创新药"), ("300059.SZ", "东方财富", "金融"),
    ("600941.SH", "中国移动", "公用事业/类债"),
]

# ---------------------------------------------------------------- 指标字典
# key, 中文名, 单位, 类型(flow=利润/现金流量表累计值, stock=资产负债表时点值, ratio=比率),
# iFinD 代码, iFinD 参数模式(period=[报告期,报表类型] / period1=[报告期]), 缩放(元→亿元)
# iFinD 代码留空 = 待确认（API 指标搜索服务故障，未能核实代码），可在 参数设置.xlsx《指标字典》里补上。
@dataclass
class Item:
    key: str
    cn: str
    unit: str
    kind: str
    ifind: str
    mode: str = "period"
    scale: float = 1e8
    wind: str = ""          # Wind WSS 字段代码（日常更新用）


ITEMS = [
    Item("revenue", "营业总收入", "亿元", "flow", "ths_operating_total_revenue_stock", wind="tot_oper_rev"),
    Item("operating_cost", "营业成本", "亿元", "flow", "ths_operating_cost_stock", wind="oper_cost"),
    Item("net_profit_parent", "归母净利润", "亿元", "flow", "ths_np_atoopc_stock", wind="np_belongto_parcomsh"),
    Item("np_deducted", "扣非归母净利润", "亿元", "flow", "", wind="deductedprofit"),
    Item("selling_expense", "销售费用", "亿元", "flow", "ths_sales_fee_stock", wind="selling_dist_exp"),
    Item("admin_expense", "管理费用", "亿元", "flow", "ths_manage_fee_stock", wind="gerl_admin_exp"),
    Item("rd_expense", "研发费用", "亿元", "flow", "", wind="rd_exp"),
    Item("fin_expense", "财务费用", "亿元", "flow", "", wind="fin_exp_is"),
    Item("operating_cash_flow", "经营活动现金流量净额", "亿元", "flow", "ths_ncf_from_oa_stock", wind="net_cash_flows_oper_act"),
    Item("capex", "购建固定资产等支付的现金", "亿元", "flow", "ths_cash_paid_for_assets_stock", wind="cash_pay_acq_const_fiolta"),
    Item("cash", "货币资金", "亿元", "stock", "ths_currency_fund_stock", wind="monetary_cap"),
    Item("trading_fin_assets", "交易性金融资产", "亿元", "stock", "", wind="tradable_fin_assets"),
    Item("accounts_receivable", "应收账款", "亿元", "stock", "ths_account_receivable_stock", wind="acct_rcv"),
    Item("receivables_financing", "应收款项融资", "亿元", "stock", "ths_receivable_financing_stock", wind="bs_financing_a/r"),
    Item("inventory", "存货", "亿元", "stock", "ths_inventory_stock", wind="inventories"),
    Item("total_current_assets", "流动资产合计", "亿元", "stock", "ths_total_current_assets_stock", wind="tot_cur_assets"),
    Item("fixed_assets_total", "固定资产合计", "亿元", "stock", "ths_fixed_asset_sum_stock", wind="fix_assets_tot"),
    Item("cip", "在建工程合计", "亿元", "stock", "ths_construction_in_process_sum_stock", wind="const_in_prog_tot"),
    Item("intangible_assets", "无形资产", "亿元", "stock", "ths_intangible_assets_stock", wind="intang_assets"),
    Item("goodwill", "商誉", "亿元", "stock", "ths_goodwill_stock", wind="goodwill"),
    Item("total_assets", "资产总计", "亿元", "stock", "ths_total_assets_stock", wind="tot_assets"),
    Item("st_loan", "短期借款", "亿元", "stock", "ths_st_loan_stock", wind="st_borrow"),
    Item("ncl_due_1y", "一年内到期的非流动负债", "亿元", "stock", "ths_noncurrent_liab_due_in1y_stock", wind="non_cur_liab_due_within_1y"),
    Item("accounts_payable", "应付账款", "亿元", "stock", "ths_accounts_payable_stock", wind="acct_payable"),
    Item("notes_payable", "应付票据", "亿元", "stock", "ths_bill_payable_stock", wind="notes_payable"),
    Item("contract_liabilities", "合同负债", "亿元", "stock", "ths_contract_liab_stock", wind="bs_cont_liab"),
    Item("total_current_liab", "流动负债合计", "亿元", "stock", "ths_total_current_liab_stock", wind="tot_cur_liab"),
    Item("lt_loan", "长期借款", "亿元", "stock", "ths_lt_loan_stock", wind="lt_borrow"),
    Item("bonds_payable", "应付债券", "亿元", "stock", "ths_bond_payable_stock", wind="bonds_payable"),
    Item("total_liabilities", "负债合计", "亿元", "stock", "ths_total_liab_stock", wind="tot_liab"),
    Item("equity_parent", "归母所有者权益", "亿元", "stock", "ths_total_equity_atoopc_stock", wind="eqy_belongto_parcomsh"),
    Item("dps_pretax", "每股股利(税前)", "元", "ratio", "ths_dividend_ps_stock", "period1", 1.0, wind="div_cashbeforetax"),
    Item("payout_ratio", "现金分红比例", "%", "ratio", "ths_dividend_ratio_stock", "period1", 1.0),
    Item("operating_profit", "营业利润", "亿元", "flow", "", wind="is_opprofit"),
    # 优先股、永续债是其他权益工具的明细，从净资产里扣除时只用合计
    Item("other_equity", "其他权益工具", "亿元", "stock", "", wind="bs_other_equity_instruments"),
    Item("other_equity_pref", "其他权益工具:优先股", "亿元", "stock", "", wind="bs_other_equity_instruments_PRE"),
    Item("other_equity_perp", "其他权益工具:永续债", "亿元", "stock", "", wind="bs_perpetual_debt"),
    # 以下只来自旧库（无 iFinD 代码）
    Item("net_working_capital", "净营运资本(旧库口径)", "亿元", "stock", ""),
    Item("roe_deducted", "ROE(扣非/加权)", "%", "ratio", ""),
]
ITEM_BY_KEY = {i.key: i for i in ITEMS}

# 行情快照指标（交易日）
# key, 中文名, 单位, iFinD 代码(仅首次建库), iFinD 参数函数, iFinD 缩放, Wind 字段, Wind 是否加 unit=1亿
MKT_ITEMS = [
    ("market_cap", "总市值", "亿元", "ths_market_value_stock", lambda d: [d], 1e8, "mkt_cap_ard", True),
    ("pb_reported", "市净率PB(数据源口径)", "倍", "ths_pb_mrq_stock", lambda d: [d], 1.0, "pb_lf", False),
    ("dy_ttm", "股息率TTM", "%", "ths_dy_ttm_stock", lambda d: [d, "100"], 1.0, "dividendyield2", False),
    ("total_shares", "总股本", "亿股", "ths_total_shares_stock", lambda d: [d], 1e8, "total_shares", True),
    ("close", "收盘价(不复权)", "元", "ths_close_price_stock", lambda d: [d, "0", d], 1.0, "close", False),
    ("amount_6m", "近半年日均成交额", "亿元", "", None, 1.0, "amt_nd", False),
]

# 近半年日均成交额：Wind 的 amt_nd 给的是 N 个交易日的合计（含当天），入库时除以天数。
# 这里是新取数表的默认天数，手上的取数表直接改那一列第 2 行
AMOUNT_DAYS = 120

# 取数表《财务-年报》页右侧的历史年末列：科目、年份。报告期写在各列第 2 行，不跟 C2 走
HIST_ITEMS = [("other_equity", range(2020, 2026))]

# ---------------------------------------------------------------- 读写参数文件
HEAD_FILL = PatternFill("solid", fgColor="1F3864")
EDIT_FILL = PatternFill("solid", fgColor="EDEDED")
EDIT_FONT = Font(color="0000CC", bold=True)


def _write_default_param_file():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "参数"
    ws.append(["分组", "参数键(勿改)", "取值", "中文名", "说明"])
    for g, k, v, cn, note in PARAM_DEFAULTS:
        ws.append([g, k, v, cn, note])
    _style_sheet(ws, [16, 22, 16, 34, 80], edit_col=3)

    ws2 = wb.create_sheet("商业模式")
    ws2.append(["代码", "公司", "商业模式"])
    for row in BIZ_DEFAULT:
        ws2.append(list(row))
    dv = DataValidation(type="list", formula1='"' + ",".join(BIZ_MODELS) + '"', allow_blank=True)
    ws2.add_data_validation(dv)
    dv.add("C2:C3000")
    _style_sheet(ws2, [14, 16, 22], edit_col=None)

    ws3 = wb.create_sheet("指标字典")
    ws3.append(["指标键(勿改)", "中文名", "单位", "类型", "Wind字段代码（日常更新）", "iFinD代码（仅首次建库）", "说明"])
    for it in ITEMS:
        note = "" if it.wind else "Wind 取数表不含此项"
        if it.key in ("net_working_capital", "roe_deducted"):
            note = "仅旧库历史数据"
        ws3.append([it.key, it.cn, it.unit, it.kind, it.wind, it.ifind, note])
    for key, cn, unit, _, _, _, wcode, _ in MKT_ITEMS:
        ws3.append([key, cn, unit, "行情", wcode, "", "行情快照"])
    _style_sheet(ws3, [22, 26, 8, 8, 30, 36, 40], edit_col=5)
    paths.CONFIG.mkdir(parents=True, exist_ok=True)
    wb.save(paths.PARAM_FILE)


def _style_sheet(ws, widths, edit_col):
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    for c in ws[1]:
        c.fill = HEAD_FILL
        c.font = Font(color="FFFFFF", bold=True)
        c.alignment = Alignment(vertical="center")
    if edit_col:
        for r in range(2, ws.max_row + 1):
            c = ws.cell(r, edit_col)
            c.fill = EDIT_FILL
            c.font = EDIT_FONT
    ws.freeze_panes = "A2"


class Params(dict):
    """参数字典：p['r_mid']；另含 biz_models（代码→商业模式）。"""

    @property
    def rates(self):
        return {"low": float(self["r_low"]), "mid": float(self["r_mid"]), "high": float(self["r_high"])}

    def yes(self, key: str) -> bool:
        return str(self.get(key)).strip() in ("是", "Y", "y", "1", "True", "true")

    def base_year(self, asof: dt.date | None = None) -> int:
        v = self.get("base_year", "自动")
        try:
            return int(v)
        except (TypeError, ValueError):
            asof = asof or dt.date.today()
            return asof.year - 1 if asof.month >= 5 else asof.year - 2

    @property
    def financial_industries(self):
        return [s.strip() for s in str(self.get("financial_industries", "")).replace("，", ",").split(",") if s.strip()]

    @property
    def exclude_st(self):
        return str(self.get("exclude_st", "是")).strip() in ("是", "Y", "y", "1", "True", "true")


def _append_missing_params():
    """新版本增加的参数：追加到已有《参数设置.xlsx》末尾（不改动已有行）。文件被 Excel 占用时跳过。"""
    try:
        if (paths.PARAM_FILE.parent / ("~$" + paths.PARAM_FILE.name)).exists():
            return
        wb = openpyxl.load_workbook(paths.PARAM_FILE)
        if "参数" not in wb.sheetnames:
            return
        ws = wb["参数"]
        have = {row[1] for row in ws.iter_rows(min_row=2, values_only=True) if row}
        miss = [r for r in PARAM_DEFAULTS if r[1] not in have]
        if not miss:
            return
        for g, k, v, cn, note in miss:
            ws.append([g, k, v, cn, note])
            c = ws.cell(ws.max_row, 3)
            c.fill = EDIT_FILL
            c.font = EDIT_FONT
        wb.save(paths.PARAM_FILE)
    except Exception:
        pass


def load_params() -> Params:
    if not paths.PARAM_FILE.exists():
        _write_default_param_file()
    p = Params({k: v for _, k, v, _, _ in PARAM_DEFAULTS})
    _append_missing_params()
    wb = openpyxl.load_workbook(paths.PARAM_FILE, data_only=True)
    if "参数" in wb.sheetnames:
        for row in wb["参数"].iter_rows(min_row=2, values_only=True):
            if row and row[1] in p and row[2] not in (None, ""):
                p[row[1]] = row[2]
    p.biz_models = {}
    if "商业模式" in wb.sheetnames:
        for row in wb["商业模式"].iter_rows(min_row=2, values_only=True):
            if row and row[0] and row[2]:
                p.biz_models[str(row[0]).strip().upper()] = str(row[2]).strip()
    # 指标字典里用户修改过的 Wind 字段代码（取数表生成时使用）
    p.wind_override = {}
    if "指标字典" in wb.sheetnames:
        for row in wb["指标字典"].iter_rows(min_row=2, values_only=True):
            if row and row[0] and row[4]:
                p.wind_override[str(row[0])] = str(row[4]).strip()
                if row[0] in ITEM_BY_KEY:
                    ITEM_BY_KEY[row[0]].wind = str(row[4]).strip()
    return p
