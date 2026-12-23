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
from .param_defs import BIZ_DEFAULT, BIZ_MODELS, PARAM_DEFAULTS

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


def edit_params(values: dict, biz: dict, names: dict) -> None:
    """改《参数设置.xlsx》里的取值和商业模式，其余内容和格式不动。biz：代码 → 商业模式，空的表示去掉。"""
    load_params()  # 没有文件时先生成，缺的新参数先补上
    wb = openpyxl.load_workbook(paths.PARAM_FILE)
    if values:
        rows = {ws_row[1].value: ws_row for ws_row in wb["参数"].iter_rows(min_row=2)}
        for k, v in values.items():
            rows[k][2].value = v
    if biz:
        if "商业模式" not in wb.sheetnames:
            wb.create_sheet("商业模式").append(["代码", "公司", "商业模式"])
        ws = wb["商业模式"]
        keep = [r for r in ws.iter_rows(min_row=2, max_col=3, values_only=True)
                if r[0] and str(r[0]).strip().upper() not in biz]
        keep += [(c, names.get(c), m) for c, m in biz.items() if m]
        for i in range(2, max(ws.max_row, len(keep) + 1) + 1):
            for j, v in enumerate(keep[i - 2] if i - 2 < len(keep) else (None, None, None), 1):
                ws.cell(i, j).value = v
    wb.save(paths.PARAM_FILE)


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
