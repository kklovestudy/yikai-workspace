"""看板计算引擎：原样搬自 engine.py（2026-12-28 版，口径以它为准，技术设计 6.2）。

只替换了输入输出，计算部分逐字保留，方便和原文件 diff 核对：
- 去掉 py312_lib 依赖自举和 XLSX / data.js / refresh.log 路径常量：工作簿由调用方传入
  （workbench.modules.board.pipeline 先用 openpyxl 整份读出、过完契约校验再交给这里）；
- log() 改为转发给调用方设置的回调（任务日志），不再写 refresh.log、不 print；
- build(wb, source_name) 接收已打开的工作簿，不再自己 load_workbook；
- add_journal 的旧记录由调用方传入，不再从 data.js / 看板 HTML 读回；
- 删去 write_data_js、publish_html、try_pdf、main 和 is_trading_day：产出改为数据集（pipeline 负责），
  交易日历迁到 workbench.calendar（去掉了把调休补班周末当交易日的 bug）；
- 删去 scan_unfinished / reuse_previous：取数表没取完时由契约校验整份挡下，保留当前看板，不拼接新旧数据。

各 load_* 函数里 `wb is None` 时自己打开 XLSX 的分支保留原样但不会走到（XLSX 为 None）。
"""
import hashlib
import math
import re
import time
from collections.abc import Callable
from datetime import datetime

import numpy as np
import openpyxl
import pandas as pd

# ---------------------------------------------------------------- 路径与常量
XLSX = None  # 原为 database01.xlsx 的路径；工作台里由调用方传入已打开的工作簿

# 预留板块表：结构同构（Date/close/EMA20/<简称>收盘价对数价格/ln(ema20)/均线偏离度），
# 差异：科创芯片整体右移一列 → 一律按列名取列，不按位置
# 2026-12-07 新增第 5 张：中证白酒（399997.SZ，结构同科创创业50，参数区 r1-r4 + 表头 r5）
SECTOR_SHEETS = ["通信设备", "科创半导体材料设备", "科创创业50", "科创芯片", "中证白酒"]

# 新增 EDB 宏观表（2026-09-19 加入）：r1=[1]!edb() 标记，r2=指标名称行，r3 起数据（c2=日期）
MACRO_SHEETS = ["A股风险指数", "A股风格", "中国大类资产价格走势", "剩余流动性与股市房市", "黄金与美债实际利率"]
MACRO_LABELS = {
    "万得全A指数:收盘价": "万得全A",
    "A股ERP": "A股ERP",
    "沪深300指数:与万得全A指数:收盘价:比值": "沪深300/全A（价值）",
    "创业板指数:与万得全A指数:收盘价:比值": "创业板指/全A（成长）",
    "中证2000指数:与万得全A指数:收盘价:比值": "中证2000/全A（微盘）",
    "中国:房屋销售价格指数:新建商品住宅:70个大中城市:同比:月:平均": "新房价格同比",
    "中国:房屋销售价格指数:二手住宅:70个大中城市:同比:月:平均": "二手房价格同比",
    "期货收盘价(活跃合约)国债期货:30年期": "30年国债期货",
    "中国:M2:同比:季:最后一条:与GDP:现价:初步核算:当季同比:差值": "M2同比−GDP同比",
    "中国:商品房销售额:累计同比:季:最后一条": "商品房销售额累计同比",
    "期货收盘价(连续):COMEX黄金": "COMEX黄金",
    "美国:国债实际收益率:10年": "美债10Y实际收益率",
}

RND = 2  # data.js 数值统一 2 位小数（与原图 hover 精度一致）


_LOG_HOOK: Callable[[str], None] | None = None


def set_logger(fn: Callable[[str], None] | None) -> None:
    """管道把任务日志的写入函数挂进来；None 表示不输出。"""
    global _LOG_HOOK
    _LOG_HOOK = fn


def log(msg: str) -> None:
    if _LOG_HOOK is not None:
        _LOG_HOOK(msg)


# ---------------------------------------------------------------- 指标（逐位复刻原脚本）
def calculate_rsi(data: pd.Series, period: int = 14) -> pd.Series:
    delta = data.diff()
    gain = delta.where(delta > 0, 0).fillna(0)
    loss = (-delta.where(delta < 0, 0)).fillna(0)
    avg_gain = gain.ewm(com=period - 1, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(com=period - 1, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def resample_to_weekly(df: pd.DataFrame) -> pd.DataFrame:
    w = df.set_index("date").resample("W-FRI").last().ffill()
    return w


def jnum(x, nd: int = RND):
    """NaN/inf → None; 其余 round。JSON 序列化为 null，前端好处理。"""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(v):
        return None
    return round(v, nd)


def jdate(ts) -> str:
    return pd.Timestamp(ts).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- 读取 + 校验
def _sheet_to_df(wb, sheet_name: str) -> pd.DataFrame:
    """从已打开的 read_only openpyxl Workbook 读取单张表为 DataFrame（第 1 行为表头），
    避免重复解压解析 xlsx（原逻辑调用 4 次 pd.read_excel + 6 次 load_workbook 共 10 次）。"""
    rows = list(wb[sheet_name].iter_rows(values_only=True))
    if not rows:
        return pd.DataFrame()
    raw_hdr = list(rows[0])
    # 剔除尾部全空列，与 pandas.read_excel 行为保持一致
    last_col = len(raw_hdr)
    while last_col > 0 and raw_hdr[last_col - 1] is None:
        if all(len(r) < last_col or r[last_col - 1] is None for r in rows[1:]):
            last_col -= 1
        else:
            break
    cols = []
    for i in range(last_col):
        h = raw_hdr[i]
        cols.append(f"Unnamed: {i}" if h is None else h)
    data = [list(r[:last_col]) + [None] * max(0, last_col - len(r)) for r in rows[1:]]
    return pd.DataFrame(data, columns=cols)


def load_allashare(wb=None) -> pd.DataFrame:
    own = wb is None
    if own:
        wb = openpyxl.load_workbook(XLSX, data_only=True, read_only=True)
    try:
        df = _sheet_to_df(wb, "万得全A")
    finally:
        if own:
            wb.close()
    df = df.rename(columns={"Date": "date", "close": "close"})
    need = {"date", "close"}
    if not need.issubset(df.columns):
        raise ValueError(f"wind All Ashare 缺列: 实际 {list(df.columns)}")
    df = df[pd.to_numeric(df["close"], errors="coerce").notna()]
    df["close"] = df["close"].astype(float)
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").reset_index(drop=True)
    if len(df) < 1300:
        raise ValueError(f"wind All Ashare 行数异常: {len(df)}（<1300）")
    if not df["date"].is_monotonic_increasing:
        raise ValueError("wind All Ashare 日期未升序")
    return df


def load_fund(wb=None) -> pd.DataFrame:
    own = wb is None
    if own:
        wb = openpyxl.load_workbook(XLSX, data_only=True, read_only=True)
    try:
        df = _sheet_to_df(wb, "万得偏股型基金指数")
    finally:
        if own:
            wb.close()
    df = df.rename(columns={"Date": "date"})
    if not {"date", "close"}.issubset(df.columns):
        raise ValueError(f"885001.WI 缺列: 实际 {list(df.columns)}")
    df = df[pd.to_numeric(df["close"], errors="coerce").notna()]
    df["close"] = df["close"].astype(float)
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").reset_index(drop=True)
    if len(df) < 800:
        raise ValueError(f"885001.WI 行数异常: {len(df)}（<800）")
    return df


def load_industry(wb=None) -> dict:
    own = wb is None
    if own:
        wb = openpyxl.load_workbook(XLSX, data_only=True, read_only=True)
    try:
        close = _sheet_to_df(wb, "industry rotate-close")
        ema20 = _sheet_to_df(wb, "industry rotate-EMA20")
    finally:
        if own:
            wb.close()
    for name, df in (("close", close), ("EMA20", ema20)):
        if not {"index code", "index name"}.issubset(df.columns):
            raise ValueError(f"industry rotate-{name} 缺 index code/index name 列")
    # 2026-11-06 用户重构：表尾保留大量空占位行 → 过滤后按代码对齐两表
    close = close.dropna(subset=["index code"]).reset_index(drop=True)
    ema20 = ema20.dropna(subset=["index code"]).reset_index(drop=True)
    if ema20["index code"].tolist() != close["index code"].tolist():
        ema20 = (ema20.set_index("index code")
                      .reindex(close["index code"])
                      .rename_axis("index code").reset_index())
    # 两表滚动窗口宽度可能不同（close 已扩列而 EMA20 未跟上）→ 按列名取交集计算
    close_dates = list(close.columns[2:])
    ema_dates = set(ema20.columns[2:])
    date_cols = [c for c in close_dates if c in ema_dates]
    dropped = [c for c in close_dates if c not in ema_dates]
    if dropped:
        log(f"[行业表] close 有而 EMA20 缺 {len(dropped)} 个日期列，LOGBIAS 仅计算交集 {len(date_cols)} 列")
    if not date_cols:
        raise ValueError("industry 两表无共同日期列")
    dates = pd.to_datetime(date_cols)
    c = close[["index code", "index name"] + date_cols].iloc[:, 2:].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    e = ema20[["index code", "index name"] + date_cols].iloc[:, 2:].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        lb = (np.log(c) - np.log(e)) * 100.0
    lb = np.where(np.isfinite(lb), lb, np.nan)
    return {
        "codes": [str(x) for x in close["index code"].tolist()],
        "names": [str(x) for x in close["index name"].tolist()],
        "dates": [jdate(d) for d in dates],
        "values": [[jnum(v) for v in row] for row in lb],
    }


# ---------------------------------------------------------------- 板块偏离度（5 张预留表，2026-12-07 起含中证白酒）
def _cell_str(v) -> str:
    return "" if v is None else str(v).strip()


def load_sectors(wb=None) -> list:
    """读 5 张板块表。close 列必须由 Wind 更新；EMA20 列若未延伸到新行
    （Wind 公式滞后），按 close 现算 EMA20（span=20, adjust=False）兜底，
    并与表内已有值比对口径（日志报告相对差）。三个展示指标始终现算：
    lnP=LN(close)、lnE=LN(EMA20)、dev=lnP−lnE（前端右轴 ×100 显示为 %）。
    表内计算列若存在且有值，顺带逐位对账防口径漂移。"""
    own = wb is None
    if own:
        wb = openpyxl.load_workbook(XLSX, data_only=True, read_only=True)
    out = []
    try:
        for sh in SECTOR_SHEETS:
            ws = wb[sh]
            rows = list(ws.iter_rows(values_only=True))
            code = name = None
            header_i = None
            for i, r in enumerate(rows[:14]):
                labels = [_cell_str(v) for v in r]
                if "证券代码" in labels:
                    k = labels.index("证券代码")
                    code = _cell_str(r[k + 1]) if k + 1 < len(r) else ""
                if "证券简称" in labels:
                    k = labels.index("证券简称")
                    name = _cell_str(r[k + 1]) if k + 1 < len(r) else ""
                if header_i is None and "Date" in labels:
                    header_i = i
            if header_i is None:
                raise ValueError(f"[{sh}] 未找到表头行（含 Date）")
            hdr = [_cell_str(v) for v in rows[header_i]]

            def find(pred, what, required=True):
                for j, h in enumerate(hdr):
                    if pred(h):
                        return j
                if required:
                    raise ValueError(f"[{sh}] 未找到列 {what}: 表头={hdr}")
                return None

            j_date = find(lambda h: h == "Date", "Date")
            j_close = find(lambda h: h.lower() == "close", "close")
            j_ema = find(lambda h: h.upper() == "EMA20", "EMA20")
            j_lnp = find(lambda h: "对数价格" in h, "对数价格", required=False)
            j_lne = find(lambda h: "ln(ema20)" in h.lower(), "ln(ema20)", required=False)
            j_dev = find(lambda h: "均线偏离度" in h, "均线偏离度", required=False)

            def num(r, j):
                if j is None:
                    return None
                v = r[j] if j < len(r) else None
                try:
                    f = float(v)
                except (TypeError, ValueError):
                    return None
                return f if math.isfinite(f) else None

            # 第一遍：收日期与 close（EMA20 允许缺失，缺了用现算兜底）
            dates, closes, sheet_emas, calc_cols = [], [], [], []
            for r in rows[header_i + 1:]:
                d = r[j_date] if j_date < len(r) else None
                if d is None or _cell_str(d) == "":
                    break
                c = num(r, j_close)
                if c is None or c <= 0:
                    continue
                dates.append(jdate(r[j_date]))
                closes.append(c)
                sheet_emas.append(num(r, j_ema))
                calc_cols.append((num(r, j_lnp), num(r, j_lne), num(r, j_dev)))
            if len(dates) < 100:
                raise ValueError(f"[{sh}] 数据行过少: {len(dates)}")
            # EMA20 现算（span=20, adjust=False）：表内值缺失时兜底
            # 口径 = Wind EXPMA 公式：[C×2 + 上期EXPMA×(N-1)]/(N+1)，即 α=2/(N+1)=2/21，
            # 与 pandas ewm(span=20, adjust=False) 严格同构；首期种子差异经 ~400 行
            # 递推已指数衰减为 0（实测与表内重叠末段相对差 ~1e-16，边界零跳变）。
            # 注：表内 EMA 种子来自更早历史，重叠段前几十行存在指数收敛的瞬态差，
            #     口径比对只看重叠段末 60 行（收敛完成区，即兜底衔接的关键区）
            ema_calc = pd.Series(closes, dtype=float).ewm(span=20, adjust=False).mean().to_numpy()
            overlap = [i for i, se in enumerate(sheet_emas) if se is not None and se > 0]
            win = set(overlap[-60:])
            n_fill = 0
            ema_rel_diff = 0.0
            lnp, lne, dev = [], [], []
            max_e = 0.0
            n_check = 0
            for i, (c, se, (sa, sb, sv)) in enumerate(zip(closes, sheet_emas, calc_cols)):
                if se is not None and se > 0:
                    e = se
                    if i in win:
                        ema_rel_diff = max(ema_rel_diff, abs(float(ema_calc[i]) - se) / se)
                else:
                    e = float(ema_calc[i])
                    n_fill += 1
                a, b = math.log(c), math.log(e)
                dv = a - b
                # 表内计算列对账（存在且非空时才比）
                if sa is not None:
                    max_e = max(max_e, abs(sa - a)); n_check += 1
                if sb is not None:
                    max_e = max(max_e, abs(sb - b)); n_check += 1
                if sv is not None:
                    max_e = max(max_e, abs(sv - dv)); n_check += 1
                lnp.append(jnum(a, 4))
                lne.append(jnum(b, 4))
                dev.append(jnum(dv, 6))
            tail = (f"与表内计算列比对 {n_check} 项, max diff {max_e:.2e}" if n_check
                    else "表内无可用计算列，跳过比对")
            fill_note = ""
            if n_fill:
                flag = "" if ema_rel_diff <= 1e-6 else "（注意：与表内口径存在差异，请核查 Wind EMA20 公式）"
                fill_note = (f" | EMA20 表内缺 {n_fill} 行已现算兜底, "
                             f"重叠末60行相对差 {ema_rel_diff:.2e}{flag}")
            log(f"[板块/{sh}] {code or '-'} {name or sh}: {len(dates)} 行, "
                f"{dates[0]} ~ {dates[-1]} | 三指标引擎现算, {tail}{fill_note}")
            out.append({"name": name or sh, "code": code or "", "dates": dates,
                        "lnP": lnp, "lnE": lne, "dev": dev})
    finally:
        if own:
            wb.close()
    return out


# ---------------------------------------------------------------- 宏观 EDB 表（5 张新增）
def load_macro(wb=None, sheet_cache: dict = None) -> list:
    """读 5 张 EDB 宏观表。r2 为指标名称行（c3..），r3 起数据（c2=日期）。
    EDB 占位 0 → None；未来日期行跳过（剩余流动性表存在未来季度占位）。"""
    today = datetime.now().date()
    own = wb is None
    if own:
        wb = openpyxl.load_workbook(XLSX, data_only=True, read_only=True)
    out = []
    try:
        for sh in MACRO_SHEETS:
            rows = list(wb[sh].iter_rows(values_only=True))
            if sheet_cache is not None and sh == "A股风格":
                sheet_cache[sh] = rows
            hdr = [_cell_str(v) for v in rows[1][2:]]
            # 2026-11-24 防坑：A股风格 sheet 用户在 J..Q 追加了风格赔率数据块（r2 只有
            # 「截止日期/当前日期」文字），连续读取会把 K/L/P/Q 价格列误收为宏观指标 →
            # 表头自 c3 起连续读取，遇第一个空列即截断（五张 EDB 表指标列均连续，不受影响）
            names = []
            for h in hdr:
                if not h:
                    break
                names.append(h)
            if not names:
                raise ValueError(f"[{sh}] 未找到指标名称行")
            labels = [MACRO_LABELS.get(n, n) for n in names]
            dates, cols = [], [[] for _ in names]
            for r in rows[2:]:
                d = r[1] if len(r) > 1 else None
                if d is None or _cell_str(d) == "":
                    continue
                try:
                    dt = pd.Timestamp(d)
                except Exception:
                    continue
                if dt.date() > today:
                    continue
                dates.append(jdate(dt))
                for k in range(len(names)):
                    v = r[2 + k] if 2 + k < len(r) else None
                    try:
                        f = float(v)
                    except (TypeError, ValueError):
                        f = None
                    if f is not None and (not math.isfinite(f) or f == 0):
                        f = None  # EDB 占位 0 → null
                    cols[k].append(jnum(f, 3))
            if len(dates) < 100:
                raise ValueError(f"[{sh}] 数据行过少: {len(dates)}")
            # 2026-11-24 瘦身：先剔除全空行压缩表级日期轴；非空率 < 50% 的稀疏序列
            # （月频/季频指标混排在日历日轴上，null 常占 97%+）改存 points=[[date, v], ...]
            # 仅非空点对；≥ 50% 的密集序列保留 values 对齐压缩轴格式（前端 seriesPoints 双读兼容）。
            # 对账：每序列输出非空值集合 md5 前 8 位 + 末值（压缩/点对化不改变值集合，改造前后应一致）。
            keep = [i for i in range(len(dates)) if any(c[i] is not None for c in cols)]
            dates2 = [dates[i] for i in keep]
            series, chk = [], []
            for k in range(len(names)):
                col = [cols[k][i] for i in keep]
                nzk = sum(1 for v in col if v is not None)
                ratio = (nzk / len(col)) if col else 0.0
                if ratio >= 0.5:
                    series.append({"label": labels[k], "values": col})
                    mode = f"values({len(col)})"
                else:
                    pts = [[dates2[i], col[i]] for i in range(len(col)) if col[i] is not None]
                    series.append({"label": labels[k], "points": pts})
                    mode = f"points({len(pts)})"
                vals = [v for v in cols[k] if v is not None]
                h5 = hashlib.md5(" ".join(f"{v:.3f}" for v in vals).encode("utf-8")).hexdigest()[:8]
                chk.append((labels[k], len(vals), h5, vals[-1] if vals else None, mode))
            log(f"[宏观/{sh}] {len(dates)} 行(压缩后 {len(dates2)}) x {len(names)} 指标, {dates[0]} ~ {dates[-1]}")
            for lb, np_, h5, last_v, mode in chk:
                log(f"  - {lb}: {mode} · 非空 {np_} · md5 {h5} · 末值 {last_v}")
            out.append({"name": sh, "dates": dates2, "series": series})
    finally:
        if own:
            wb.close()
    return out


# ---------------------------------------------------------------- 红利资产择时（股债收益差通道）
def load_dividend(wb=None) -> dict:
    """红利资产择时表（布局：左块 c2 日期/c3 中证红利全收益 H00922/c4 10Y国债收益率；
    右块 c6 日期/c7 000922 股息率(近12个月，发布方口径)，两块同日期对齐）。
    股债收益差 = 股息率 − 10Y收益率（2026-12-21 用户改定口径，旧口径 10Y − 股息率 已废弃）；
    均值与 σ 取扩张窗口（min 60 期，历史全样本概率分布），
    均值 ±1σ / ±2σ 构成通道。"""
    own = wb is None
    if own:
        wb = openpyxl.load_workbook(XLSX, data_only=True, read_only=True)
    try:
        rows = list(wb["红利资产择时"].iter_rows(values_only=True))
    finally:
        if own:
            wb.close()

    def num(v):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None

    header_i = None
    for i, r in enumerate(rows[:14]):
        if _cell_str(r[1] if len(r) > 1 else None) == "Date":
            header_i = i
            break
    if header_i is None:
        raise ValueError("[红利资产择时] 未找到 Date 表头行")

    dates, idxv, y10v, divv = [], [], [], []
    for r in rows[header_i + 1:]:
        d = _cell_str(r[1]) if len(r) > 1 else ""
        if d == "":
            break
        try:
            dates.append(jdate(pd.Timestamp(r[1])))
        except Exception:
            continue
        idxv.append(num(r[2]) if len(r) > 2 else None)
        y10v.append(num(r[3]) if len(r) > 3 else None)
        divv.append(num(r[6]) if len(r) > 6 else None)

    spread_raw = []
    for y, dv in zip(y10v, divv):
        spread_raw.append(dv - y if (y is not None and dv is not None) else None)
    s = pd.Series(spread_raw, dtype=float)
    ex = s.expanding(min_periods=60)
    mean = ex.mean()
    sd = ex.std(ddof=0)

    def band(m, sdv, k):
        if m is None or sdv is None or np.isnan(m) or np.isnan(sdv):
            return None
        return jnum(m + k * sdv, 3)

    out = {"name": "红利资产择时", "dates": dates,
           "index": [jnum(v, 2) for v in idxv],
           "spread": [jnum(v, 4) for v in spread_raw],
           "mean": [jnum(v, 4) for v in mean],
           "band1u": [band(mean.iloc[k], sd.iloc[k], 1) for k in range(len(dates))],
           "band1d": [band(mean.iloc[k], sd.iloc[k], -1) for k in range(len(dates))],
           "band2u": [band(mean.iloc[k], sd.iloc[k], 2) for k in range(len(dates))],
           "band2d": [band(mean.iloc[k], sd.iloc[k], -2) for k in range(len(dates))]}
    n_sp = sum(1 for v in spread_raw if v is not None)
    log(f"[红利/择时] {len(dates)} 行 ({dates[0]} ~ {dates[-1]}), 收益差非空 {n_sp}, "
        f"最新 spread {next((v for v in reversed(spread_raw) if v is not None), None):.4f}")
    return out


# ---------------------------------------------------------------- 白酒行业看板（2026-11-06 新增）
LIQUOR_SHEET = "白酒行业看板"
BOAT_ANCHOR_OLD = "2012-03-01"   # 刻舟求剑对标起点：2012-03-01 ↔ 2024-01-01 后首个交易日


def load_liquor(wb=None) -> dict:
    """白酒行业看板 sheet（布局由用户 2026-11-06 定义）：
    表1  B2:L15   盈利预测表（行2-3双层表头 + 行4-15 共 12 家公司，B 列板块分组）；
    图1  Q/S 列   申万白酒Ⅱ(801125.SI) PE(TTM)（R 列为其收盘价，2024-01-02 起）；
    图2  U/W 列   飞天茅台批价/出厂价比值（V）与 贵州茅台PE/沪深300（W），日历日，2021-01-04 起；
    图3  Z/AA 列  白酒指数 2012-01-04~2016-12-30 全序列；锚点 2012-03-01 起（AB 列为 sheet 内预对齐
         的 2024 序列但已滞后，弃用）→ 新序列按用户要求取图1 R 列收盘（2024-01-02 起），
         交易日对交易日与旧序列对齐（左轴 2012~2016，右轴 2024~今）。"""
    own = wb is None
    if own:
        wb = openpyxl.load_workbook(XLSX, data_only=True, read_only=True)
    try:
        rows = list(wb[LIQUOR_SHEET].iter_rows(values_only=True))
    finally:
        if own:
            wb.close()

    def num(v):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None

    def is_date(v):
        return hasattr(v, "year")

    # ---- 表1：盈利预测表（行4-15，索引 3..14；B 列板块前向填充） ----
    forecast = []
    group = ""
    for r in rows[3:15]:
        code = _cell_str(r[2] if len(r) > 2 else None)
        name = _cell_str(r[3] if len(r) > 3 else None)
        if not code and not name:
            continue
        g = _cell_str(r[1] if len(r) > 1 else None)
        if g:
            group = g

        def sval(v, nd=2):
            f = num(v)
            if f is not None:
                return round(f, nd)
            s = _cell_str(v)
            return s if s else None

        forecast.append({
            "group": group, "code": code, "name": name,
            "mcap": sval(r[4] if len(r) > 4 else None),
            "np26": sval(r[5] if len(r) > 5 else None),
            "np27": sval(r[6] if len(r) > 6 else None),
            "pe": sval(r[7] if len(r) > 7 else None),
            "ssp": sval(r[8] if len(r) > 8 else None),
            "sspe": sval(r[9] if len(r) > 9 else None),
            "div": sval(r[10] if len(r) > 10 else None, nd=4),
            "dy": sval(r[11] if len(r) > 11 else None, nd=4),
        })
    if len(forecast) < 5:
        raise ValueError(f"[白酒] 盈利预测表行数异常: {len(forecast)}")

    # ---- 图1：PE(TTM) 序列（Q 日期 / R 收盘 / S PE，行8起；首个空日期即数据块结束） ----
    pe_dates, pe_close, pe_vals = [], [], []
    for r in rows[7:]:
        d = r[16] if len(r) > 16 else None
        if not is_date(d):
            if pe_dates:
                break
            continue
        pe_dates.append(jdate(d))
        pe_close.append(num(r[17]) if len(r) > 17 else None)
        pe_vals.append(num(r[18]) if len(r) > 18 else None)
    if len(pe_dates) < 100:
        raise ValueError(f"[白酒] PE 序列行数异常: {len(pe_dates)}")

    # ---- 图2：批价/出厂价 与 相对PE（U 日期 / V / W，行5起，日历日） ----
    mt_dates, mt_ratio, mt_relpe = [], [], []
    for r in rows[4:]:
        d = r[20] if len(r) > 20 else None
        if not is_date(d):
            if mt_dates:
                break
            continue
        mt_dates.append(jdate(d))
        mt_ratio.append(num(r[21]) if len(r) > 21 else None)
        mt_relpe.append(num(r[22]) if len(r) > 22 else None)
    if len(mt_dates) < 100:
        raise ValueError(f"[白酒] 茅台批价序列行数异常: {len(mt_dates)}")

    # ---- 图3：刻舟求剑（Z 日期 / AA 旧序列；锚点 2012-03-01 起；新序列 = 图1 R 列收盘） ----
    z_dates, z_vals = [], []
    for r in rows[2:]:
        d = r[25] if len(r) > 25 else None
        if not is_date(d):
            if z_dates:
                break
            continue
        z_dates.append(jdate(d))
        z_vals.append(num(r[26]) if len(r) > 26 else None)
    if len(z_dates) < 200:
        raise ValueError(f"[白酒] 刻舟求剑旧序列行数异常: {len(z_dates)}")
    ai = next((i for i, d in enumerate(z_dates) if d >= BOAT_ANCHOR_OLD), None)
    if ai is None:
        raise ValueError(f"[白酒] 未找到锚点日期 {BOAT_ANCHOR_OLD}")
    left_dates, left_vals = z_dates[ai:], z_vals[ai:]

    pe_last = next((v for v in reversed(pe_vals) if v is not None), None)
    log(f"[白酒/表1] 盈利预测 {len(forecast)} 家")
    log(f"[白酒/图1] PE(TTM) {len(pe_vals)} 点 ({pe_dates[0]} ~ {pe_dates[-1]}), "
        f"最新 {pe_last if pe_last is None else f'{pe_last:.2f}x'}")
    nr = sum(1 for v in mt_ratio if v is not None)
    nw = sum(1 for v in mt_relpe if v is not None)
    log(f"[白酒/图2] 茅台批价/出厂价 非空 {nr}, 相对PE 非空 {nw} ({mt_dates[0]} ~ {mt_dates[-1]})")
    log(f"[白酒/图3] 刻舟求剑: 旧序列 {len(left_dates)} 交易日 ({left_dates[0]} ~ {left_dates[-1]}), "
        f"新序列 {len(pe_close)} 交易日 ({pe_dates[0]} ~ {pe_dates[-1]}), 锚点 {BOAT_ANCHOR_OLD}↔{pe_dates[0]}")

    return {
        "forecast": forecast,
        "pe": {"dates": pe_dates, "close": [jnum(v, 2) for v in pe_close],
               "pe": [jnum(v, 2) for v in pe_vals]},
        "maotai": {"dates": mt_dates, "ratio": [jnum(v, 4) for v in mt_ratio],
                   "relpe": [jnum(v, 4) for v in mt_relpe]},
        "boat": {"left_dates": left_dates, "left_vals": [jnum(v, 2) for v in left_vals],
                 "right_dates": pe_dates, "right_vals": [jnum(v, 2) for v in pe_close],
                 "anchor_old": BOAT_ANCHOR_OLD, "anchor_new": pe_dates[0]},
    }


# ---------------------------------------------------------------- 猪周期（2026-11-09 新增）
HOG_SHEET = "猪周期"


def load_hog(wb=None) -> dict:
    """猪周期 sheet 布局：r1 标题，r2 指标名称（C=中国:CPI:食品烟酒:畜肉类:猪肉:当月同比，
    D=中国:存栏数:能繁母猪:同比），r3 起数据（B 列月末日期）。
    能繁母猪为季频发布，Wind 未更新的月份落 0 —— 0 一律视为缺失，
    否则会把"未公布"画成"同比持平"，制造虚假拐点。"""
    own = wb is None
    if own:
        wb = openpyxl.load_workbook(XLSX, data_only=True, read_only=True)
    try:
        rows = list(wb[HOG_SHEET].iter_rows(values_only=True))
    finally:
        if own:
            wb.close()

    def num(v):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None

    dates, cpi, sow = [], [], []
    for r in rows[1:]:
        d = r[1] if len(r) > 1 else None
        if not hasattr(d, "year"):
            continue
        c = num(r[2] if len(r) > 2 else None)
        s = num(r[3] if len(r) > 3 else None)
        if c is None and s is None:
            continue
        dates.append(f"{d.year:04d}-{d.month:02d}")
        cpi.append(None if c is None else round(c, 2))
        sow.append(None if not s else round(s, 2))

    last_cpi = next((dates[i] for i in range(len(dates) - 1, -1, -1) if cpi[i] is not None), None)
    last_sow = next((dates[i] for i in range(len(dates) - 1, -1, -1) if sow[i] is not None), None)
    log(f"猪周期: CPI猪肉 {sum(1 for v in cpi if v is not None)} 点 (至 {last_cpi}) | "
        f"能繁母猪 {sum(1 for v in sow if v is not None)} 点 (至 {last_sow})")
    return {"dates": dates, "cpi": cpi, "sow": sow, "lead_months": 6,
            "last_cpi": last_cpi, "last_sow": last_sow}


# ---------------------------------------------------------------- 风格赔率模型（2026-11-24 新增）
STYLE_GROUPS = [
    {"key": "g1", "date_col": 9, "grow_col": 10, "value_col": 11,      # J / K / L
     "grow_name": "国证成长", "grow_code": "399370.SZ",
     "value_name": "国证价值", "value_code": "399371.SZ",
     "title": "国证成长 vs 国证价值"},
    {"key": "g2", "date_col": 14, "grow_col": 15, "value_col": 16,     # O / P / Q
     "grow_name": "科创创业50", "grow_code": "931643.CSI",
     "value_name": "中证红利全收益", "value_code": "H00922.CSI",
     "title": "科创创业50 vs 中证红利全收益"},
]


def _sma_rsi14(ratio: pd.Series) -> pd.Series:
    """SMA 口径 RSI14（用户指定：Gain/Loss 取 14 日简单移动平均，非 Wilder ewm；
    Loss14=0 → RSI=100）。比值 R=G/V，ΔR 为日变动。"""
    delta = ratio.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    g14 = gain.rolling(14, min_periods=14).mean()
    l14 = loss.rolling(14, min_periods=14).mean()
    with np.errstate(divide="ignore", invalid="ignore"):
        rsi = 100 - 100 / (1 + g14 / l14)
    return rsi.where(l14 != 0, 100.0)


def load_style_odds(wb=None, sheet_cache: dict = None) -> dict:
    """「A股风格」sheet 两组风格赔率块（华安基金风格赔率模型口径，用户 2026-11-24 定义）：
    组1 J/K/L（国证成长 vs 国证价值），组2 O/P/Q（科创创业50 vs 中证红利全收益）。
    r3=名称行（J3=日期/K3=成长/L3=价值），r4=代码行（Date/…），r5 起数据。
    防坑：r1/r2 为参数区与 EDB 表头（K1/P1 是起始日期参数），必须从 r5 读起；
    过滤空值或 <=0 异常行，按日期升序。指标逐组计算：
      spread40 = 成长40日涨幅% − 价值40日涨幅%；MA242 = 其 242 日简单移动平均；
      P90/P10 = 全样本有效 spread40 分位数；RSI14 = 成长/价值比值 SMA14 口径；
      RSI_MA242；双共振：过热 = spread40>P90 且 RSI14>70；超跌 = spread40<P10 且 RSI14<30。
    P90/P10、MA242、RSI14 均基于全样本一次性预计算，前端时间窗口只缩放显示区间。"""
    if sheet_cache is not None and "A股风格" in sheet_cache:
        rows = sheet_cache["A股风格"]
    else:
        own = wb is None
        if own:
            wb = openpyxl.load_workbook(XLSX, data_only=True, read_only=True)
        try:
            rows = list(wb["A股风格"].iter_rows(values_only=True))
        finally:
            if own:
                wb.close()

    def num(v):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None

    out = {}
    for g in STYLE_GROUPS:
        dc, gc, vc = g["date_col"], g["grow_col"], g["value_col"]
        recs = []
        for r in rows[4:]:                      # r5 起数据（索引 4）
            d = r[dc] if dc < len(r) else None
            if not hasattr(d, "year"):
                if recs:
                    break                        # 数据块结束（日期列断档）
                continue
            gv = num(r[gc] if gc < len(r) else None)
            vv = num(r[vc] if vc < len(r) else None)
            if gv is None or vv is None or gv <= 0 or vv <= 0:
                continue                         # 过滤空值 / <=0 异常行
            recs.append((d, gv, vv))
        if len(recs) < 300:
            raise ValueError(f"[风格赔率/{g['key']}] 有效行数异常: {len(recs)}")
        recs.sort(key=lambda x: x[0])            # 日期升序

        df = pd.DataFrame(recs, columns=["date", "g", "v"])
        dates = [jdate(t) for t in df["date"]]
        gv = df["g"].astype(float)
        vv = df["v"].astype(float)

        spread = (gv / gv.shift(40) - 1) * 100 - (vv / vv.shift(40) - 1) * 100
        ma = spread.rolling(242, min_periods=242).mean()
        sv = spread.dropna()
        p90 = float(np.percentile(sv, 90))
        p10 = float(np.percentile(sv, 10))
        rsi = _sma_rsi14(gv / vv)
        rma = rsi.rolling(242, min_periods=242).mean()

        last_spread = float(spread.iloc[-1])
        last_pct = round(float((sv <= last_spread).mean() * 100), 1)
        hot_mask = (spread > p90) & (rsi > 70)
        dip_mask = (spread < p10) & (rsi < 30)
        hot_pts = [spread.iat[i] if bool(hot_mask.iat[i]) else None for i in range(len(dates))]
        dip_pts = [spread.iat[i] if bool(dip_mask.iat[i]) else None for i in range(len(dates))]

        out[g["key"]] = {
            "title": g["title"],
            "grow": g["grow_name"], "grow_code": g["grow_code"],
            "value": g["value_name"], "value_code": g["value_code"],
            "dates": dates, "n": len(dates),
            "start": dates[0], "end": dates[-1],
            "spread": [jnum(x) for x in spread],
            "ma": [jnum(x) for x in ma],
            "rsi": [jnum(x) for x in rsi],
            "rsi_ma": [jnum(x) for x in rma],
            "p90": jnum(p90), "p10": jnum(p10),
            "hot": [jnum(x) for x in hot_pts],
            "dip": [jnum(x) for x in dip_pts],
            "last_pct": last_pct,
        }
        log(f"[风格赔率/{g['key']}] {g['title']}: {len(dates)} 交易日 ({dates[0]} ~ {dates[-1]}) | "
            f"P10 {p10:.2f}% / P90 {p90:.2f}% | 最新({dates[-1]}) 40日差 {last_spread:.2f}% · "
            f"MA242 {float(ma.iloc[-1]):.2f}% · RSI14 {float(rsi.iloc[-1]):.2f} · "
            f"RSI_MA242 {float(rma.iloc[-1]):.2f} · 分位 {last_pct:.1f}% | "
            f"双共振 过热 {int(hot_mask.sum())} / 超跌 {int(dip_mask.sum())} 点")
    return out


# ================================================================ 筹码与周期 / 海外传导 / 风格判定（2026-12-23 新增）
# 数据来自 9 张新 sheet（见「筹码指标字典」）；任何一张缺失都只记日志并跳过，不影响原有看板。
# 时点纪律：月度数据按「月末 + 20 天」才可用；季报持仓按法定披露截止日之后才可用。
STAGES = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII"]
STAGE_INFO = {
    "I": ("场内资金加仓", "金融蓝筹、价值", "持股不动；二次回踩不破前低是确认信号"),
    "II": ("存量博弈", "价值让位给真成长", "研究 EPS 变化，按 ROE/PE、净利率/PE、ROE/PB 排序挖低估"),
    "III": ("场外资金入场初期", "主题、低估值回归、并购重组", "沿 60 日线持有，挖低估值板块的估值提升"),
    "IV": ("场外资金入场高潮", "业绩最好或政策概念", "最后的 20% 不赚；留意基金发行天量与单顶"),
    "V": ("场内资金减仓（A浪）", "前期被遗忘的板块轮炒", "止损要快、准、狠，逃离后不回头"),
    "VI": ("场内资金博弈（B浪）", "红利 + 微盘", "看盈利与流动性决定反弹长短，不当作新牛市"),
    "VII": ("资金少量外流", "低估值、有业绩、有成长", "只留估值低、业绩稳、流动性好的品种"),
    "VIII": ("资金大量外流（C浪）", "普跌", "等 ERP 到极值、抛压衰竭，再看第 I 段信号"),
}
POLE = 1.6            # ERP 之摆：|z| ≥ 1.6 视为触及「±2σ 附近」的极值区
PUB_LAG = 20          # 月度数据可用时点 = 月末 + 20 天


def _rows(wb, name):
    if name not in wb.sheetnames:
        log(f"[筹码] 缺少 sheet「{name}」，相关图表跳过")
        return None
    return list(wb[name].iter_rows(values_only=True))


def _edb_frame(rows) -> pd.DataFrame:
    """r2 指标名（C 列起）、r3 起数据、B 列日期。空值保留为 NaN；0 是真值（如 IPO 暂停），不剔除。"""
    names = []
    for h in rows[1][2:]:
        if not _cell_str(h):
            break
        names.append(_cell_str(h))
    idx, data = [], []
    for r in rows[2:]:
        d = r[1] if len(r) > 1 else None
        if not hasattr(d, "year") or pd.Timestamp(d) > pd.Timestamp.now():
            continue
        idx.append(pd.Timestamp(d).normalize())
        data.append([r[2 + k] if 2 + k < len(r) else None for k in range(len(names))])
    f = pd.DataFrame(data, index=idx, columns=names).apply(pd.to_numeric, errors="coerce")
    return f[~f.index.duplicated(keep="last")].sort_index()


def _lst(s, nd=2):
    return [jnum(v, nd) for v in s]


def _pct_rank(s: pd.Series, win: int, minp: int) -> pd.Series:
    """滚动历史分位（0–100），只用到当期为止的数据。"""
    return s.rolling(win, min_periods=minp).apply(lambda a: (a <= a[-1]).mean() * 100, raw=True)


def _asof(s: pd.Series, idx, lag_days=PUB_LAG) -> pd.Series:
    """低频序列按发布滞后对齐到日频轴。"""
    s = s.dropna()
    t = pd.Series(s.values, index=s.index + pd.Timedelta(days=lag_days))
    return t.reindex(t.index.union(idx)).ffill().reindex(idx)


# ---- 「筹码面」读取：按指标名找列，不依赖列的位置；只取 start 之后的数据 ----
CHIP_SHEET = "筹码面"
PARAM_SHEET, ARCHIVE_SHEET = "参数设置", "历史存档"     # 可改的参数；停更的 iFinD 历史数据
_SW = r"申万行业指数:([^:]+)$"
# 内部指标名 → (表, 频率, 单位, 起始日, 列名匹配规则, 用于图表, 选项)
#   选项：zero=0 是真值（lead=开头的 0 也是，如 2009 年初 IPO 暂停）；nojan=1 月不公布；fill=用存档补缺口；nocheck=币种/口径本就与存档不同，不做比对；recent=只比对最近 N 期；splice=早期口径不同的部分改用存档；hint=停更时建议在 Wind 里找的指标
CHIP_SPEC = {
    "M1(货币):同比": ("m", "月", "%", "2005-01-01", r"M1.*同比$", "k4", {"zero": 1}),
    "M2(货币和准货币):同比": ("m", "月", "%", "2005-01-01", r"M2.*同比$", "k4", {}),
    "社会融资规模存量:期末同比": ("m", "月", "%", "2014-12-01", r"社会融资规模存量.*同比$", "k4", {}),
    "超额存款准备金率(超储率):金融机构": ("m", "季", "%", "2008-01-01", r"超额存款准备金率.*金融机构$", "k5", {}),
    "商业银行:人民币超额备付金率": ("m", "季", "%", "2010-01-01", r"人民币超额备付金率", "k5", {}),
    "沪市:A股:新增账户数:当月值": ("m", "月", "万户", "2006-01-01", r"A股.*新增(开户|账户)数", "k7", {}),
    "金融机构:人民币存款余额:住户": ("m", "月", "亿元", "2007-01-01", r"存款余额.*(住户|居民)|(住户|居民).*存款余额|境内存款:住户存款", "k7", {"hint": "金融机构:人民币存款余额:住户（居民户），月"}),
    "首发金额:A股": ("m", "月", "亿元", "2009-01-01", r"首发.*(筹资|募集)?金额", "k8", {"zero": 1, "lead": 1}),
    "高管增减持:净增减持金额": ("m", "月", "万元", "2012-01-01", r"高管增减持:净增减持金额", "k8", {}),
    "股票总成交金额:当月值": ("m", "月", "亿元", "2008-01-01", r"股票总成交金额:当月值", "k9", {"fill": 1}),
    "沪深股票总市值": ("m", "月", "亿元", "2008-01-01", r"深交所.*股票总?市(价总)?值", "k7、k9", {"fill": 1}),
    "BCI:企业利润前瞻指数": ("m", "月", "指数", "2011-01-01", r"BCI:企业利润前瞻指数", "k10", {}),
    "PPI:当月同比": ("m", "月", "%", "2008-01-01", r"PPI:当月同比$", "k10", {"zero": 1}),
    "银行结售汇:以美元计价:差额:银行代客": ("m", "月", "亿美元", "2010-01-01", r"银行代客结售汇(顺差|差额)|结售汇.*差额.*代客", "k15", {}),
    "银行代客结汇金额:货物贸易": ("m", "月", "亿美元", "2010-01-01", r"结汇金额:货物贸易", "k15", {}),
    "货币当局:资产:国外资产:外汇": ("m", "月", "亿元", "2009-12-01", r"国外资产:外汇|中央银行外汇占款", "k15", {"recent": 60, "splice": "金融机构口径（含商业银行）", "hint": "货币当局:国外资产:外汇（即央行外汇占款），月，人民币计价"}),
    "民间固定资产投资:累计同比": ("m", "月", "%", "2012-01-01", r"民间固定资产投资.*累计同比$", "k11", {"zero": 1, "nojan": 1}),
    "QFII及RQFII渠道净流入": ("m", "半年", "亿美元", "2013-01-01", r"QFII及RQFII渠道净流入", "k3", {}),
    "DR007": ("d", "日", "%", "2015-01-01", r"DR007", "k5", {"hint": "DR007（存款类机构质押式回购加权利率:7天），日"}),
    "沪深两市:融资融券余额": ("d", "日", "亿元", "2010-03-01", r"融资融券余额$", "k6", {}),
    "新成立基金份额:偏股型基金": ("d", "日", "亿份", "2008-01-01", r"新成立基金份额:偏股型", "k6", {}),
    "美国:国债收益率:10年": ("d", "日", "%", "1999-01-01", r"^美国:国债(到期)?收益率:10年$", "k14、k16、k17、f2", {"hint": "美国:国债收益率:10年（名义；不是“实际收益率”），日"}),
    "中国:国债收益率:10年": ("d", "日", "%", "2015-01-01", r"^中国:国债收益率:10年$|中债国债到期收益率:10年$", "k5、k14、f2", {"ref": "中债国债到期收益率:10年"}),
    "美国:美元指数": ("d", "日", "点", "2015-01-01", r"美元指数$", "k11、f2", {}),
    "纳斯达克综合指数": ("d", "日", "点", "1999-01-01", r"纳斯达克综合指数$", "k16、k17", {}),
    "中间价:美元兑人民币": ("d", "日", "元/美元", "2014-01-01", r"中间价:美元兑人民币$", "k14", {}),
    "港股通:累计净买入": ("d", "日", "亿港元", "2020-12-01", r"港股通:累计(买入成交净额|净买入额)\(港币\)", "k3", {"nocheck": 1}),
}


AUX = {}                                                       # load_aux 填充，供各计算函数共用


def _blocks(rows, keys) -> dict:
    """一张 sheet 里并排放多个小表：第 3 行是表头，用首列表头名定位；首列为空的行跳过。"""
    head = [_cell_str(v) for v in (rows[2] if len(rows) > 2 else ())]
    out = {}
    for k in keys:
        if k not in head:
            log(f"[参数] 找不到表头「{k}」，相关内容跳过")
            continue
        a = head.index(k)
        e = a
        while e < len(head) and head[e]:
            e += 1
        data = [[x[c] if c < len(x) else None for c in range(a, e)] for x in rows[3:] if a < len(x) and _cell_str(x[a])]
        out[k] = pd.DataFrame(data, columns=head[a:e])
    return out


def load_aux(wb) -> None:
    """读「参数设置」与「历史存档」。缺表时记日志，其余照常计算。"""
    AUX.clear()
    p, h = _rows(wb, PARAM_SHEET), _rows(wb, ARCHIVE_SHEET)
    if p:
        t = _blocks(p, ["行业", "主题指数", "代码", "起始"])
        AUX.update({"sector": t.get("行业"), "theme": t.get("主题指数"), "defense": t.get("代码"), "defense_hist": t.get("起始")})
    if h:
        for k, f in _blocks(h, ["月度日期", "日度日期", "季末日期"]).items():
            AUX[k[:2]] = f.set_index(pd.to_datetime(f[k])).drop(columns=k).apply(pd.to_numeric, errors="coerce")


def _scan_chip_sheet(wb):
    """返回 {列名: (Series, 来源)}。日期列 = 该列左侧最近的一个含日期的列。"""
    it = wb[CHIP_SHEET].iter_rows(values_only=True)
    head = [next(it, ()) for _ in range(40)]
    ncol = max(len(x) for x in head)
    cell = lambda x, c: x[c] if c < len(x) else None
    dcols = [c for c in range(ncol) if sum(hasattr(cell(x, c), "year") for x in head[2:]) >= 5]
    cols, src = {}, {}
    for c in range(ncol):
        n = _cell_str(cell(head[1], c))
        left = [k for k in dcols if k < c]
        if not n or n == "指标名称" or c in dcols or not left:
            continue
        cols[c] = (n, left[-1])
        tag = _cell_str(cell(head[0], left[-1]))
        src[c] = "iFinD 专题报表" if "专题报表" in tag else "同花顺 iFinD 函数" if "iFinD" in tag else "Wind 函数"
    use = {}                                                   # 只读用得到的列，且只取各自起始日之后
    for c, (n, dc) in cols.items():
        st = [pd.Timestamp(v[3]) for v in CHIP_SPEC.values() if re.search(v[4], n)]
        if re.search(_SW, n):
            st.append(pd.Timestamp("2014-01-01"))
        if st:
            use[c] = (dc, min(st).to_pydatetime())
    buf = {c: ([], []) for c in use}
    import itertools
    for x in itertools.chain(head[2:], it):
        L = len(x)
        for c, (dc, st) in use.items():
            if c < L:
                t, v = x[dc], x[c]
                if type(v) in (int, float) and hasattr(t, "year") and t >= st:
                    buf[c][0].append(t); buf[c][1].append(v)
    out = {}
    for c, (t, v) in buf.items():
        z = pd.Series(v, index=pd.DatetimeIndex(t).normalize(), dtype=float).sort_index()
        out.setdefault(cols[c][0], (z[~z.index.duplicated(keep="last")], src[c]))
    unused = [n for c, (n, _) in cols.items() if c not in use]
    return out, unused


def _scale_to(new, ref, recent=600):
    """与存档比对，返回 (换算倍数, 一致比例)。倍数只允许 10 的整数次幂，用来识别 户/万户、点/百万点 之类的单位差。"""
    j = pd.concat([new, ref], axis=1, keys=["n", "o"]).dropna()
    j = j[(j["o"] != 0) & (j["n"] != 0)].iloc[-recent:]
    if len(j) < 6:
        return 1.0, None
    q = (j["o"] / j["n"]).median()
    if not q > 0:
        return 1.0, 0.0
    k = 10.0 ** round(math.log10(q))
    return k, float(((j["n"] * k - j["o"]).abs() <= j["o"].abs() * .03 + .051).mean())


def load_chips(wb) -> dict:
    """读「筹码面」；缺失或口径不符的指标用「历史存档」顶上，并标记停更。"""
    if CHIP_SHEET not in wb.sheetnames:
        log(f"[筹码] 缺少 sheet「{CHIP_SHEET}」，相关图表跳过")
        return None
    live, unused = _scan_chip_sheet(wb)
    old = {n: f[n].dropna() for k in ("月度", "日度") if AUX.get(k) is not None for f in [AUX[k]] for n in f.columns}
    if old:
        if "沪市:股票:市价总值" in old:
            old["沪深股票总市值"] = old["沪市:股票:市价总值"] + old["深交所:上市公司市价总值:期末值"] / 100
    now, box, status = pd.Timestamp.now().normalize(), {"m": {}, "d": {}}, []
    for key, (tb, fq, unit, start, pat, charts, opt) in CHIP_SPEC.items():
        ref = old.get(opt.get("ref", key))
        me = (lambda z: z.groupby(z.index + pd.offsets.MonthEnd(0)).last()) if tb == "m" else (lambda z: z)
        ref = me(ref) if ref is not None else None
        got, note = None, ""
        for n, (z, src) in live.items():
            if not re.search(pat, n):
                continue
            z = z[z.index >= start]
            z = z[z.index <= now]                              # 当月尚未走完的月度值（记在月末）不提前使用
            nz = z[z != 0]
            if nz.empty:
                note = f"「{n}」没有数值，请在 Excel 刷新后保存"
                continue
            if opt.get("zero"):                                # 首末有效值之间的 0 是真值，其余 0 是占位
                z = z[z.index[0] if opt.get("lead") else nz.index[0]:nz.index[-1]]
                if opt.get("nojan"):
                    z = z[(z != 0) | (z.index.month != 1)]
            else:
                z = nz
            z = me(z)
            k, agree = (1.0, None) if opt.get("nocheck") or ref is None else _scale_to(z, ref, opt.get("recent", 600))
            if agree is not None and agree < .75:
                note = f"「{n}」与历史口径不符（仅 {agree:.0%} 一致），未采用"
                log(f"[筹码] {key}：{note}")
                continue
            got = (n, z * k, src, k, agree)
            break
        x = {"key": key, "freq": fq, "unit": unit, "charts": charts, "state": "live", "note": note}
        if got:
            n, z, src, k, agree = got
            if opt.get("fill") and ref is not None:
                miss = ref.index.difference(z.index)
                if len(miss):
                    z = z.combine_first(ref)
                    x["note"] = f"{jdate(miss[0])[:7]} 至 {jdate(miss[-1])[:7]} 的 {len(miss)} 个缺口用存档补齐"
            if opt.get("splice") and ref is not None:
                j = pd.concat([z, ref], axis=1, keys=["n", "o"]).dropna()
                dif = j.index[(j["n"] / j["o"] - 1).abs() > .003]
                if len(dif):
                    z = pd.concat([ref[:dif[-1]], z[z.index > dif[-1]]])
                    x["note"] = f"该列 {jdate(dif[-1])[:7]} 及以前是{opt['splice']}，这一段改用存档"
            if k != 1:
                x["note"] = (x["note"] + "；" if x["note"] else "") + f"单位已自动换算（×{k:g}）"
            x.update(col=n, src=src, sheet=CHIP_SHEET)
            if src == "iFinD 专题报表":
                x["state"], x["note"] = "manual", "Excel 函数取不到，请查 iFinD 专题报表后手工填入（见操作手册第六节）"
        elif ref is not None:
            z = ref[ref.index >= start]
            x.update(col=key, src="iFinD 存档", sheet=ARCHIVE_SHEET, state="frozen",
                     note=(note + "。" if note else "") + (f"请在「筹码面」新增：{opt['hint']}" if opt.get("hint") else ""))
        else:
            log(f"[筹码] {key}：筹码面与存档都没有数据")
            z = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
            x.update(col="", src="无", sheet="", state="none", note=note)
        box[tb][key] = z
        x.update(first=jdate(z.index[0]) if len(z) else "", last=jdate(z.index[-1]) if len(z) else "", n=len(z), v=jnum(z.iloc[-1], 4) if len(z) else None)
        status.append(x)
    raw = {"m": pd.DataFrame(box["m"]).sort_index(), "d": pd.DataFrame(box["d"]).sort_index(), "status": status}
    raw["st"] = {x["key"]: x for x in status}
    raw["old_cn10"] = old.get("中债国债到期收益率:10年", pd.Series(dtype=float, index=pd.DatetimeIndex([])))
    # 申万一级行业：市盈率（季均）与指数点位分开识别；没有点位列时，主线识别沿用存档
    sw = {n: v[0] for n, v in live.items() if re.search(_SW, n)}
    q_end = now + pd.offsets.QuarterEnd(0)
    pe = {re.search(_SW, n).group(1): z[(z > 0) & (z.index <= q_end)] for n, z in sw.items() if "市盈率" in n}
    raw["pe"] = pd.DataFrame(pe).sort_index() if pe else None
    raw["sector"], raw["grp"], raw["sec_mean"] = _sector_index({n: z for n, z in sw.items() if "市盈率" not in n and "市净率" not in n}, now, status)
    if pe:
        z = raw["pe"]
        status.append({"key": f"申万一级行业市盈率（{z.shape[1]} 个）", "freq": "季", "unit": "倍", "charts": "k13", "state": "live", "note": "季度均值；末行为本季至今", "col": "市盈率:申万行业指数:{行业}",
                       "src": "Wind 函数", "sheet": CHIP_SHEET, "first": jdate(z.index[0]), "last": jdate(min(z.index[-1], now)), "n": len(z), "v": None})
    for t, k in (("live", "自动更新"), ("manual", "需手动更新"), ("frozen", "停更，用存档"), ("none", "无数据")):
        ns = [x["key"] for x in status if x["state"] == t]
        if ns:
            log(f"[筹码] {k} {len(ns)} 项" + ("" if t == "live" else "：" + "、".join(ns)))
    if unused:
        log(f"[筹码] 筹码面中未用到的列：{'、'.join(unused)}")
    div = [r for r in wb["红利资产择时"].iter_rows(min_col=2, max_col=4, values_only=True)
           if hasattr(r[0], "year") and isinstance(r[1], (int, float)) and isinstance(r[2], (int, float)) and r[2]]
    x = pd.DataFrame(div, columns=["d", "idx", "y"]).set_index("d").sort_index()
    x = x[~x.index.duplicated()]
    raw["div_idx"] = x["idx"].astype(float)
    y = x["y"].astype(float)                                  # 2015 起沿用原表
    o10 = raw["old_cn10"]                                     # 2008–2014 年只有存档
    st = raw["st"]["中国:国债收益率:10年"]
    if st["state"] == "live":
        y = raw["d"]["中国:国债收益率:10年"].dropna().combine_first(y)
    else:                                                     # 筹码面没有时退回「红利资产择时」表
        st.update(state="live", src="Wind 函数", sheet="红利资产择时", col="10Y 国债", first=jdate(y.index[0]), last=jdate(y.index[-1]), n=len(y), v=jnum(y.iloc[-1], 4))
    st["note"] = "2008–2014 年用存档"
    raw["cn10"] = pd.concat([o10[o10.index < y.index[0]], y]).sort_index()
    log(f"[筹码] 月度 {raw['m'].shape[0]} 行 x {raw['m'].shape[1]} 指标；日度 {raw['d'].shape[0]} 行 x {raw['d'].shape[1]} 指标；末月 {jdate(raw['m'].index[-1])}")
    return raw


def _sector_index(px, now, status):
    """返回 (季末点位表, 行业→大类)。筹码面若有「申万行业指数:{行业}」点位列，与存档核对后接在存档之后。"""
    g, A = AUX.get("sector"), AUX.get("季末")
    if g is None or A is None:
        return None, {}, False
    grp = {str(k).strip(): str(v).strip() for k, v in zip(g.iloc[:, 0], g.iloc[:, 1])}
    x = {"key": f"申万一级行业指数点位（{A.shape[1]} 个）", "freq": "季末", "unit": "点", "charts": "f1、f3", "state": "frozen", "col": "申万行业指数:一级行业:{行业}", "src": "iFinD 存档",
         "sheet": ARCHIVE_SHEET, "note": "请在「筹码面」加 31 个行业的指数点位（月频或日频）", "v": None}
    new, avg, bad = {}, {}, []
    for n, z in px.items():
        k = re.search(_SW, n).group(1)
        if k not in A.columns:
            continue
        z = z[(z > 0) & (z.index <= now + pd.offsets.QuarterEnd(0))]
        q = z.groupby(z.index + pd.offsets.QuarterEnd(0)).last()
        o = A[k].copy(); o.index = o.index + pd.offsets.QuarterEnd(0)
        jn = pd.concat([q, o.iloc[:-1]], axis=1, keys=["n", "o"]).dropna()
        if len(jn) >= 6 and ((jn["n"] / jn["o"] - 1).abs() <= .005).mean() >= .9:
            new[k] = (q, z.index[-1])
        elif len(jn) >= 6 and (jn["n"] / jn["o"] - 1).abs().median() <= .08 and z.index.to_series().diff().dt.days.median() <= 31:
            avg[k] = (q, z.index[-1])                         # 月频均值：量级吻合但不等于期末值
        else:
            bad.append(k)
    if len(new) == A.shape[1]:
        N = pd.DataFrame({k: v[0] for k, v in new.items()})
        O = A.copy(); O.index = O.index + pd.offsets.QuarterEnd(0)
        F = N.combine_first(O).loc[O.index[0]:]
        end = min(min(v[1] for v in new.values()), now)
        F.index = [t if t <= end else end for t in F.index]
        x.update(state="live", src="Wind 函数", sheet=CHIP_SHEET, note="")
        A = F[A.columns]
    elif len(avg) == A.shape[1]:
        A = pd.DataFrame({k: v[0] for k, v in avg.items()})[A.columns].dropna(how="all")
        A = A.loc["2014-12-31":]
        end = min(min(v[1] for v in avg.values()), now)
        A.index = [t if t <= end else end for t in A.index]
        x.update(state="live", src="Wind 函数", sheet=CHIP_SHEET, freq="月均", note="取数为月均值，按“季末月均值”计算超额收益，万得全A 用同口径。改成期末值后会自动切换")
        x.update(first=jdate(A.index[0]), last=jdate(A.index[-1]), n=len(A))
        status.append(x)
        return A, grp, True
    elif new or avg or bad:
        x["note"] = f"筹码面已有 {len(new)} 个行业点位核对通过，{len(bad)} 个不符（{'、'.join(bad[:5])}），31 个齐全后才会启用。常见原因：季频取了均值，应取期末值"
    x.update(first=jdate(A.index[0]), last=jdate(A.index[-1]), n=len(A))
    status.append(x)
    return A, grp, False


def load_stage_labels(wb) -> dict:
    """人工标注：八段、三因素、风格复盘。B2 单元格是人工结论，优先于引擎。"""
    out = {"stage_manual": None, "stages": [], "factors": [], "style_manual": None, "style": []}
    s = lambda v: jdate(v) if hasattr(v, "year") else None
    r = _rows(wb, "八段论标注")
    if r:
        v = _cell_str(r[1][1]).upper().translate(str.maketrans({"Ⅰ": "I", "Ⅱ": "II", "Ⅲ": "III", "Ⅳ": "IV", "Ⅴ": "V", "Ⅵ": "VI", "Ⅶ": "VII", "Ⅷ": "VIII"}))
        if v and v not in STAGES:
            log(f"[标注] 八段论标注!B2「{v}」不是 I–VIII，已忽略")
        out["stage_manual"] = v if v in STAGES else None
        out["stages"] = [{"cycle": _cell_str(x[0]), "stage": _cell_str(x[1]), "start": s(x[2]), "end": s(x[3]),
                          "why": _cell_str(x[4]), "ok": _cell_str(x[5]) in ("是", "已确认")}
                         for x in r[4:] if len(x) > 5 and _cell_str(x[1]) in STAGES and s(x[2])]
    r = _rows(wb, "三因素标注")
    if r:
        out["factors"] = [{"id": x[0], "start": s(x[1]), "end": s(x[2]), "erp": _cell_str(x[3]), "liq": _cell_str(x[4]),
                           "prof": _cell_str(x[5]), "state": _cell_str(x[6])} for x in r[2:] if len(x) > 6 and s(x[1])]
    r = _rows(wb, "风格复盘标注")
    if r:
        out["style_manual"] = _cell_str(r[1][1]) or None
        out["style"] = [{"kind": _cell_str(x[0]), "name": _cell_str(x[1]), "start": s(x[2]), "end": s(x[3]),
                         "why": _cell_str(x[4]), "src": _cell_str(x[5])} for x in r[4:] if len(x) > 5 and s(x[2])]
    return out


def calc_erp_pendulum(macro) -> pd.DataFrame:
    """ERP 3 年滚动均值与 ±1σ/±2σ；state=+1 表示上次触及「便宜」极、正向「贵」摆动（对股市好），−1 反之。"""
    t = next(x for x in macro if x["name"] == "A股风险指数")
    s = next(x for x in t["series"] if x["label"] == "A股ERP")
    e = pd.Series(s["values"], index=pd.to_datetime(t["dates"]), dtype=float).dropna()
    r = e.rolling(726, min_periods=242)
    f = pd.DataFrame({"erp": e, "mean": r.mean(), "sd": r.std()})
    f["z"] = (f["erp"] - f["mean"]) / f["sd"]
    st, pole, out, pd_ = 0, None, [], []
    for t_, z in f["z"].items():
        if z >= POLE:
            st, pole = 1, t_
        elif z <= -POLE:
            st, pole = -1, t_
        out.append(st); pd_.append(pole)
    f["state"], f["pole"] = out, pd_
    return f


def _month_table(raw, close) -> pd.DataFrame:
    m = raw["m"]
    f = pd.DataFrame(index=pd.date_range("2008-01-31", m.index[-1], freq="ME"))
    g = lambda n: m[n].reindex(f.index)
    f["close"] = close.resample("ME").last().reindex(f.index)
    f["m1"], f["m2"], f["sf"] = g("M1(货币):同比"), g("M2(货币和准货币):同比"), g("社会融资规模存量:期末同比")
    f["sc"] = f["m1"] - f["m2"]
    f["res"], f["exc"] = g("超额存款准备金率(超储率):金融机构"), g("商业银行:人民币超额备付金率")
    f["acct"], f["dep"] = g("沪市:A股:新增账户数:当月值"), g("金融机构:人民币存款余额:住户")
    f["cap"] = g("沪深股票总市值")
    f["depr"] = f["dep"] / f["cap"]
    f["ipo"], f["ins"] = g("首发金额:A股"), g("高管增减持:净增减持金额") / 1e4             # 万元 → 亿元
    f["amt"] = g("股票总成交金额:当月值")
    f["turn"] = f["amt"] / f["cap"] * 100
    f["ret"] = f["close"].pct_change() * 100
    f["eff"] = f["ret"] / f["turn"]
    f["eff3"] = f["ret"].rolling(3).sum() / f["turn"].rolling(3).sum()
    f["bci"], f["ppi"] = g("BCI:企业利润前瞻指数"), g("PPI:当月同比")
    f["st"], f["gd"] = g("银行结售汇:以美元计价:差额:银行代客"), g("银行代客结汇金额:货物贸易")
    f["settle"] = f["st"].rolling(6).sum() / f["gd"].rolling(6).sum() * 100
    f["fxr"] = g("货币当局:资产:国外资产:外汇").diff()
    f["pinv"] = g("民间固定资产投资:累计同比")
    fd = raw["d"]["新成立基金份额:偏股型基金"].dropna().resample("ME").sum()
    f["fund"] = fd.reindex(f.index)
    mg = raw["d"]["沪深两市:融资融券余额"].dropna()
    f["margin"] = mg.resample("ME").last().reindex(f.index)
    return f


def calc_three_factors(mt, pend, labels) -> dict:
    """三因素逐月好/坏（+1/−1/0=数据不足）。
    ERP：之摆方向；流动性：M1、社融同比较 6 个月前的方向（社融不跨 2017-01 口径断点）；盈利：BCI 利润前瞻（3 个月均值）的 6 个月方向。"""
    e = pend["state"].resample("ME").last().reindex(mt.index)
    m1 = mt["m1"].rolling(3, min_periods=1).mean()
    sf = mt["sf"].copy()
    d_sf = sf.diff(6)
    d_sf[(sf.index >= "2017-01-01") & (sf.index < "2017-07-01")] = np.nan
    comb = lambda *a: np.sign(pd.concat([np.sign(x) for x in a], axis=1).mean(axis=1))
    liq = comb(m1.diff(6), d_sf)
    liq = liq.where(liq != 0, np.sign(m1.diff(3)))
    bci = mt["bci"].rolling(3, min_periods=2).mean()
    prof = np.sign(bci.diff(6))                               # 盈利只看 BCI 利润前瞻；2012 年前没有 BCI，用 PPI 代替
    prof = prof.where(prof.notna() & (prof != 0), np.sign(mt["ppi"].diff(6)))
    f = pd.DataFrame({"erp": e, "liq": liq, "prof": prof}).fillna(0).astype(int)
    zh = {"好": 1, "坏": -1}
    cmp_, hit = [], {k: [0, 0] for k in f}
    for L in labels:
        a = pd.Timestamp(L["start"]); b = pd.Timestamp(L["end"]) if L["end"] else None
        if b is None:                                          # 第 11 段原文只有起点，不参与对照
            continue
        seg = f[(f.index > a) & (f.index <= b)]
        row = {"id": L["id"], "start": L["start"], "end": L["end"], "state": L["state"]}
        for k in f:
            v = seg[k][seg[k] != 0]
            eng = 0 if len(v) < max(2, len(seg) * .5) else int(np.sign(v.sum()))
            row[k] = [zh.get(L[k], 0), eng]
            if eng:
                hit[k][1] += 1; hit[k][0] += int(eng == zh.get(L[k]))
        cmp_.append(row)
    log("[三因素] 与 PPT 区间一致：" + "，".join(f"{k} {a}/{b}" for k, (a, b) in hit.items()))
    last = f.iloc[-1]
    good, bad = int((last == 1).sum()), int((last == -1).sum())
    verdict = "趋势上涨条件具备" if good >= 2 else "三项不利：趋势下跌" if bad == 3 else "两项不利：缺乏趋势上涨动力" if bad == 2 else "信号不足"
    return {"dates": [jdate(x) for x in f.index], "erp": f["erp"].tolist(), "liq": f["liq"].tolist(), "prof": f["prof"].tolist(),
            "compare": cmp_, "hit": hit, "now": {k: int(last[k]) for k in f}, "good": good, "bad": bad, "verdict": verdict}


def _swing(v, th=0.08):
    """从窗口最高点 H 往后找：A 浪低点（首个反弹 ≥8% 的低点）、其后反弹高点 B。返回相对下标。"""
    h = int(np.argmax(v)); lo = h; a = b = None
    for i in range(h + 1, len(v)):
        if a is None:
            if v[i] < v[lo]:
                lo = i
            elif v[i] >= v[lo] * (1 + th):
                a, b = lo, i
        elif v[i] > v[b]:
            b = i
    return h, a, b


def _stage_features(df, wk, raw, mt, pend, nature, idx_eval):
    c = df.set_index("date")["close"]
    ix = c.index
    F = pd.DataFrame({"c": c})
    F["ma60"] = c.rolling(60).mean()
    F["ma60s"] = F["ma60"].diff(20)
    F["above"] = (c > F["ma60"]).rolling(40).mean()
    F["rng"] = c.rolling(120).max() / c.rolling(120).min() - 1
    F["dd3"] = c / c.rolling(726, min_periods=242).max() - 1
    F["hi250"] = c.rolling(250).max()
    z = pend["z"].reindex(ix).ffill()
    F["z"], F["zmax"], F["zmin60"], F["z3"] = z, z.rolling(250, min_periods=60).max(), z.rolling(60).min(), z.diff(60)
    mg = raw["d"]["沪深两市:融资融券余额"].dropna().reindex(ix.union(raw["d"].index)).ffill().reindex(ix)
    F["mg1"], F["mg3"] = mg.pct_change(20) * 100, mg.pct_change(60) * 100
    F["mgp"] = _pct_rank(mg, 726, 242)
    F["mgpk"] = mg / mg.rolling(250, min_periods=60).max() - 1
    a = mt["acct"]
    F["ac"] = _asof(a.rolling(3).mean() / a.rolling(12).mean(), ix)
    F["acp"] = _asof(_pct_rank(a.rolling(3).mean(), 36, 24), ix)
    F["fdp"] = _asof(_pct_rank(mt["fund"].rolling(3).sum(), 36, 24), ix, 1)
    F["tnp"] = _asof(_pct_rank(mt["turn"], 36, 24), ix, 5)
    F["tn3"] = _asof(mt["turn"].rolling(2).mean() / mt["turn"].shift(2).rolling(3).mean() - 1, ix, 5)
    F["ef"] = _asof(mt["eff3"] - mt["eff3"].shift(3), ix, 5)
    F["m1d"] = _asof(mt["m1"].diff(3), ix)
    sfd = mt["sf"].diff(3); sfd[(sfd.index >= "2017-01-01") & (sfd.index < "2017-04-30")] = np.nan
    F["sfd"] = _asof(sfd, ix)
    F["set3"] = _asof(mt["settle"].diff(3), ix)
    F["fx3"] = _asof(mt["fxr"].rolling(3).sum(), ix)
    w = pd.Series(wk["rsi"].values, index=wk.index)
    F["wr8"] = w.rolling(8).min().reindex(ix.union(w.index)).ffill(limit=8).reindex(ix)
    for k in ("保险", "公募", "ETF", "外资"):
        s = nature.get(k) if nature else None
        F["n_" + k] = np.nan if s is None else _asof(s, ix, 0)
    F = F.loc[idx_eval].copy()
    v = c.to_numpy(); pos = {t: i for i, t in enumerate(ix)}
    sw = []
    for t in F.index:
        i = pos[t]; s0 = max(0, i - 499); seg = v[s0:i + 1]
        h, a_, b_ = _swing(seg)
        low = int(h + np.argmin(seg[h:]))
        r = {"H": seg[h], "dH": i - s0 - h, "low": seg[low], "dlow": i - s0 - low}
        if a_ is not None:
            r.update(A=seg[a_], B=seg[b_], dB=i - s0 - b_, dA=i - s0 - a_)
        sw.append(r)
    return F.join(pd.DataFrame(sw, index=F.index))


def _stage_rules():
    n = lambda *x: all(v == v and v is not None for v in x)
    def T(cond, *need):
        return bool(cond()) if n(*need) else None
    dd = lambda r: r.c / r.H - 1
    reb = lambda r: r.c / r.low - 1
    return {
        "I": [("ERP 处便宜极（z ≥ 1.5）", lambda r: T(lambda: r.z >= 1.5, r.z)),
              ("距 3 年高点回撤 ≥ 25%", lambda r: T(lambda: r.dd3 <= -.25, r.dd3)),
              ("换手率处 3 年低位（≤ 40 分位）", lambda r: T(lambda: r.tnp <= 40, r.tnp)),
              ("低点出现 ≥ 15 日未再破，且离低点不超过 20%", lambda r: T(lambda: r.dlow >= 15 and reb(r) <= .20, r.low)),
              ("两融不再明显流出（20 日 ≥ −2%）", lambda r: T(lambda: r.mg1 >= -2, r.mg1))],
        "II": [("ERP 自便宜极回落 ≥ 0.5", lambda r: T(lambda: r.zmax >= 1.5 and r.zmax - r.z >= .5, r.z, r.zmax)),
               ("两融平稳（60 日变动 ±10% 内）", lambda r: T(lambda: abs(r.mg3) <= 10, r.mg3)),
               ("开户平稳（3月/12月均值 0.7–1.3）", lambda r: T(lambda: .7 <= r.ac <= 1.3, r.ac)),
               ("120 日振幅 ≤ 25%", lambda r: T(lambda: r.rng <= .25, r.rng)),
               ("低点已过 ≥ 60 日且未再破", lambda r: T(lambda: r.dlow >= 60 and reb(r) >= .08, r.low))],
        "III": [("站上 MA60 且均线上行", lambda r: T(lambda: r.c > r.ma60 and r.ma60s > 0, r.ma60, r.ma60s)),
                ("40 日内 ≥ 85% 时间在 MA60 上方", lambda r: T(lambda: r.above >= .85, r.above)),
                ("M1 或社融回升", lambda r: T(lambda: r.m1d > 0 or (r.sfd == r.sfd and r.sfd > 0), r.m1d)),
                ("两融温和上升（60 日 +3% 以上）", lambda r: T(lambda: r.mg3 >= 3, r.mg3)),
                ("开户高于年均（3月/12月 ≥ 1.05）", lambda r: T(lambda: r.ac >= 1.05, r.ac)),
                ("ERP 未到昂贵极（z > −1.5）", lambda r: T(lambda: r.zmin60 > -1.5, r.zmin60)),
                ("外资或保险净增持", lambda r: T(lambda: max(r.n_外资, r.n_保险) > 0, r.n_外资, r.n_保险)),
                ("净结汇率回升且外汇占款转增", lambda r: T(lambda: r.set3 > 0 and r.fx3 > 0, r.set3, r.fx3))],
        "IV": [("ERP 近 60 日触及昂贵极（z ≤ −1.5）", lambda r: T(lambda: r.zmin60 <= -1.5, r.zmin60)),
               ("开户处 3 年高位（≥ 85 分位）", lambda r: T(lambda: r.acp >= 85, r.acp)),
               ("两融处 3 年高位（≥ 90 分位）", lambda r: T(lambda: r.mgp >= 90, r.mgp)),
               ("新发偏股基金处 3 年高位（≥ 85 分位）", lambda r: T(lambda: r.fdp >= 85, r.fdp)),
               ("距 1 年高点 5% 以内", lambda r: T(lambda: r.c >= r.hi250 * .95, r.hi250)),
               ("推动效率下降", lambda r: T(lambda: r.ef < 0, r.ef)),
               ("公募或 ETF 净增持", lambda r: T(lambda: max(r.n_公募, r.n_ETF) > 0, r.n_公募, r.n_ETF))],
        "V": [("自顶部回撤 ≥ 10%，见顶不超过 90 日", lambda r: T(lambda: dd(r) <= -.10 and r.dH <= 90, r.H)),
              ("顶部后尚无 ≥ 8% 的反弹", lambda r: T(lambda: r.dH > 0 and r.A != r.A and dd(r) <= -.08, r.H)),
              ("跌破 MA60", lambda r: T(lambda: r.c < r.ma60, r.ma60)),
              ("两融自 1 年高点拐头（回落 2–20%）", lambda r: T(lambda: -20 <= r.mgpk * 100 <= -2, r.mgpk)),
              ("公募净减持", lambda r: T(lambda: r.n_公募 < 0, r.n_公募)),
              ("净结汇率回落", lambda r: T(lambda: r.set3 < 0, r.set3))],
        "VI": [("较 A 浪低点反弹 ≥ 8%", lambda r: T(lambda: r.A == r.A and r.c >= r.A * 1.08, r.H)),
               ("仍低于前高 3% 以上", lambda r: T(lambda: r.A == r.A and dd(r) <= -.03, r.H)),
               ("反弹高点出现在 40 日内", lambda r: T(lambda: r.A == r.A and r.dB <= 40, r.H)),
               ("两融低于 1 年高点（不创新高）", lambda r: T(lambda: r.mgpk <= -.03, r.mgpk)),
               ("见顶 30–320 日", lambda r: T(lambda: 30 <= r.dH <= 320, r.H))],
        "VII": [("反弹高点低于前高，且已自反弹高点回落 ≥ 3%", lambda r: T(lambda: r.A == r.A and r.B < r.H * .97 and r.c <= r.B * .97, r.H)),
                ("仍在 A 浪低点上方", lambda r: T(lambda: r.A == r.A and r.c > r.A, r.H)),
                ("两融 60 日回落", lambda r: T(lambda: r.mg3 < 0, r.mg3)),
                ("换手率回落", lambda r: T(lambda: r.tn3 < 0, r.tn3)),
                ("ERP 回升", lambda r: T(lambda: r.z3 > 0, r.z3)),
                ("净结汇率回落", lambda r: T(lambda: r.set3 < 0, r.set3))],
        "VIII": [("跌破 A 浪低点", lambda r: T(lambda: r.A == r.A and r.low < r.A and r.c < r.A * 1.03, r.H)),
                 ("两融加速下降（60 日 ≤ −5%）", lambda r: T(lambda: r.mg3 <= -5, r.mg3)),
                 ("近 8 周周线 RSI ≤ 35", lambda r: T(lambda: r.wr8 <= 35, r.wr8)),
                 ("位于下行的 MA60 之下", lambda r: T(lambda: r.c < r.ma60 and r.ma60s < 0, r.ma60, r.ma60s)),
                 ("开户低于年均（3月/12月 < 0.95）", lambda r: T(lambda: r.ac < .95, r.ac)),
                 ("公募净减持", lambda r: T(lambda: r.n_公募 < 0, r.n_公募))],
    }


# 八段条件用到的数据源：键 → (名称, 提供方, 所在 sheet, 原始指标, 看板图表 id, 频率, 发布滞后天数)
STAGE_SOURCES = {
    "px": ("万得全A 收盘", "Wind", "万得全A", "881001.WI 收盘价", "m1", "D", 0),
    "rsi": ("万得全A 周线 RSI", "Wind（引擎计算）", "万得全A", "由 881001.WI 收盘价按周重采样计算 RSI14", "m3", "D", 0),
    "erp": ("A股 ERP", "Wind EDB", "A股风险指数", "100 ÷ 沪深两市市盈率TTM − 10Y 国债；z 为 3 年滚动", "n0", "D", 0),
    "margin": ("两融余额", "", "", "沪深两市:融资融券余额", "k6", "D", 0),
    "fund": ("新成立偏股基金", "", "", "新成立基金份额:偏股型基金（按月求和）", "k6", "M", 1),
    "acct": ("沪市新增开户", "", "", "沪市:A股:新增账户数:当月值", "k7", "M", PUB_LAG),
    "turn": ("月换手率", "", "", "股票总成交金额 ÷（沪市 + 深市总市值）", "k9", "M", 5),
    "eff": ("推动效率", "", "", "3 个月涨跌幅 ÷ 3 个月换手率", "k9", "M", 5),
    "m1": ("M1 同比", "", "", "M1(货币):同比", "k4", "M", PUB_LAG),
    "sf": ("社融存量同比", "", "", "社会融资规模存量:期末同比", "k4", "M", PUB_LAG),
    "settle": ("6 个月净结汇率", "", "", "代客结售汇顺差 ÷ 货物贸易结汇金额", "k15", "M", PUB_LAG),
    "fx": ("外汇占款", "", "", "货币当局:资产:国外资产:外汇", "k15", "M", PUB_LAG),
    "hold": ("机构净增持扩散度", "财务工作台", "资金属性-季度", "前十大流通股东口径，按披露截止日启用", "k12", "Q", 0),
}
STAGE_RAW = {"margin": ["沪深两市:融资融券余额"], "fund": ["新成立基金份额:偏股型基金"], "acct": ["沪市:A股:新增账户数:当月值"], "turn": ["股票总成交金额:当月值", "沪深股票总市值"],
             "eff": ["股票总成交金额:当月值", "沪深股票总市值"], "m1": ["M1(货币):同比"], "sf": ["社会融资规模存量:期末同比"],
             "settle": ["银行结售汇:以美元计价:差额:银行代客", "银行代客结汇金额:货物贸易"], "fx": ["货币当局:资产:国外资产:外汇"]}


def _stage_meta():
    """与 _stage_rules 逐条对应：(当前实测值, 用到的数据源)。实测值取自判定所用的同一行特征，不另算。"""
    ok = lambda *x: all(v is not None and v == v for v in x)
    P = lambda f, *k: (lambda r: f(r) if ok(*[getattr(r, a) for a in k]) else "数据不足")
    dd, reb = lambda r: (r.c / r.H - 1) * 100, lambda r: (r.c / r.low - 1) * 100
    z = P(lambda r: f"z = {r.z:+.2f}", "z")
    mg3 = P(lambda r: f"60 日 {r.mg3:+.1f}%", "mg3")
    ac = P(lambda r: f"3月/12月均值 = {r.ac:.2f}", "ac")
    st3 = P(lambda r: f"3 个月 {r.set3:+.1f}pct", "set3")
    gm = P(lambda r: f"公募扩散度 {r.n_公募:+.1f}%", "n_公募")
    pk = P(lambda r: f"距 1 年高点 {r.mgpk * 100:+.1f}%", "mgpk")
    ab = lambda f: (lambda r: f(r) if ok(r.A) else "顶部后还没有 ≥8% 的反弹")
    return {
        "I": [(z, ["erp"]), (P(lambda r: f"回撤 {r.dd3 * 100:.1f}%", "dd3"), ["px"]), (P(lambda r: f"{r.tnp:.0f} 分位", "tnp"), ["turn"]),
              (P(lambda r: f"低点已过 {r.dlow:.0f} 日，高出低点 {reb(r):.1f}%", "low"), ["px"]), (P(lambda r: f"20 日 {r.mg1:+.1f}%", "mg1"), ["margin"])],
        "II": [(P(lambda r: f"1 年最高 z {r.zmax:+.2f}，现 {r.z:+.2f}", "z", "zmax"), ["erp"]), (mg3, ["margin"]), (ac, ["acct"]),
               (P(lambda r: f"振幅 {r.rng * 100:.1f}%", "rng"), ["px"]), (P(lambda r: f"低点已过 {r.dlow:.0f} 日，高出低点 {reb(r):.1f}%", "low"), ["px"])],
        "III": [(P(lambda r: f"收盘 {r.c:.0f}，MA60 {r.ma60:.0f}，20 日变动 {r.ma60s:+.0f}", "ma60", "ma60s"), ["px"]), (P(lambda r: f"{r.above * 100:.0f}% 的时间在上方", "above"), ["px"]),
                (P(lambda r: f"3 个月：M1 {r.m1d:+.1f}pct" + (f"，社融 {r.sfd:+.1f}pct" if ok(r.sfd) else ""), "m1d"), ["m1", "sf"]), (mg3, ["margin"]), (ac, ["acct"]),
                (P(lambda r: f"60 日最低 z = {r.zmin60:+.2f}", "zmin60"), ["erp"]), (P(lambda r: f"外资 {r.n_外资:+.1f}%，保险 {r.n_保险:+.1f}%", "n_外资", "n_保险"), ["hold"]),
                (P(lambda r: f"净结汇率 {r.set3:+.1f}pct，外汇占款 {r.fx3:+.0f} 亿元（3 个月）", "set3", "fx3"), ["settle", "fx"])],
        "IV": [(P(lambda r: f"60 日最低 z = {r.zmin60:+.2f}", "zmin60"), ["erp"]), (P(lambda r: f"{r.acp:.0f} 分位", "acp"), ["acct"]), (P(lambda r: f"{r.mgp:.0f} 分位", "mgp"), ["margin"]),
               (P(lambda r: f"{r.fdp:.0f} 分位", "fdp"), ["fund"]), (P(lambda r: f"距 1 年高点 {(r.c / r.hi250 - 1) * 100:.1f}%", "hi250"), ["px"]), (P(lambda r: f"较 3 个月前 {r.ef:+.2f}", "ef"), ["eff"]),
               (P(lambda r: f"公募 {r.n_公募:+.1f}%，ETF {r.n_ETF:+.1f}%", "n_公募", "n_ETF"), ["hold"])],
        "V": [(P(lambda r: f"回撤 {dd(r):.1f}%，见顶 {r.dH:.0f} 日", "H"), ["px"]), (lambda r: f"已反弹至 {r.B:.0f}（A 浪低点 {r.A:.0f}）" if ok(r.A) else "尚无反弹", ["px"]),
              (P(lambda r: f"收盘 {r.c:.0f}，MA60 {r.ma60:.0f}", "ma60"), ["px"]), (pk, ["margin"]), (gm, ["hold"]), (st3, ["settle"])],
        "VI": [(ab(lambda r: f"较 A 浪低点 {(r.c / r.A - 1) * 100:+.1f}%"), ["px"]), (ab(lambda r: f"距前高 {dd(r):.1f}%"), ["px"]), (ab(lambda r: f"反弹高点在 {r.dB:.0f} 日前"), ["px"]), (pk, ["margin"]),
               (P(lambda r: f"见顶 {r.dH:.0f} 日", "H"), ["px"])],
        "VII": [(ab(lambda r: f"反弹高点 {r.B:.0f}，前高 {r.H:.0f}，现 {r.c:.0f}"), ["px"]), (ab(lambda r: f"收盘 {r.c:.0f}，A 浪低点 {r.A:.0f}"), ["px"]), (mg3, ["margin"]),
                (P(lambda r: f"近 2 个月较前 3 个月 {r.tn3 * 100:+.0f}%", "tn3"), ["turn"]), (P(lambda r: f"z 60 日 {r.z3:+.2f}", "z3"), ["erp"]), (st3, ["settle"])],
        "VIII": [(ab(lambda r: f"最低 {r.low:.0f}，A 浪低点 {r.A:.0f}，现 {r.c:.0f}"), ["px"]), (mg3, ["margin"]), (P(lambda r: f"8 周最低 {r.wr8:.1f}", "wr8"), ["rsi"]),
                 (P(lambda r: f"收盘 {r.c:.0f}，MA60 {r.ma60:.0f}，20 日变动 {r.ma60s:+.0f}", "ma60", "ma60s"), ["px"]), (ac, ["acct"]), (gm, ["hold"])],
    }


def _stage_sources(df, wk, raw, mt, pend, nd, nature, asof) -> dict:
    """每个数据源在本次判定中实际用到的最后一期（已扣发布滞后）、最新值与是否过期。"""
    d, close = raw["d"], df.set_index("date")["close"]
    ser = {"px": (close, "点", 0), "rsi": (pd.Series(wk["rsi"].values, index=wk.index), "", 1), "erp": (pend["erp"], "%", 2),
           "margin": (d["沪深两市:融资融券余额"], "亿元", 0), "fund": (mt["fund"], "亿份/月", 0), "acct": (mt["acct"], "万户", 1),
           "turn": (mt["turn"], "%", 1), "eff": (mt["eff3"], "", 2), "m1": (mt["m1"], "%", 1), "sf": (mt["sf"], "%", 1),
           "settle": (mt["settle"], "%", 1), "fx": (mt["fxr"], "亿元/月", 0)}
    out = {}
    for k, (name, prov, sheet, ind, chart, fq, lag) in STAGE_SOURCES.items():
        x = {"name": name, "prov": prov, "sheet": sheet, "ind": ind, "chart": chart, "freq": {"D": "日", "M": "月", "Q": "季"}[fq], "frozen": False}
        if k in STAGE_RAW:
            st = [raw["st"][n] for n in STAGE_RAW[k]]
            uniq = lambda f: " + ".join(dict.fromkeys(y[f] for y in st))
            x.update(prov=uniq("src") + ("（引擎计算）" if k in ("turn", "eff", "settle") else ""), sheet=uniq("sheet"), frozen=any(y["state"] == "frozen" for y in st))
            if len(st) == 1:
                x["ind"] = st[0]["col"] + ("（按月求和）" if k == "fund" else "")
        if k == "hold":
            if not nature or not nd:
                continue
            n = int((nd["公募"].index <= asof).sum())           # nd 自第 2 期起、按披露截止日索引（同日的 Q4/Q1 只留后者）
            rel = [p for p in nature["periods"][1:] if _disclose(pd.Timestamp(p)) <= asof]
            if not n or not rel:
                continue
            t, i = pd.Timestamp(rel[-1]), nature["periods"].index(rel[-1])
            x.update(v="，".join(f"{c} {nature['cats'][c]['diff'][i]:+.1f}%" for c in ("保险", "公募", "ETF", "外资")), unit="")
        else:
            s, unit, nd_ = ser[k]
            s = s.dropna()
            s = s[s.index + pd.Timedelta(days=lag) <= (asof + pd.Timedelta(days=6) if k == "rsi" else asof)]
            if s.empty:
                continue
            t = min(s.index[-1], asof) if k == "rsi" else s.index[-1]   # 周线以周五标记，未走完的一周记为截止日
            x.update(v=f"{s.iloc[-1]:,.{nd_}f}", unit=unit)
        x["date"], x["stale"] = jdate(t), bool((asof - t).days > {"D": 7, "M": 55, "Q": 215}[fq])
        out[k] = x
    log("[八段] 数据源：" + "；".join(f"{x['name']} {x['date']}{'（过期）' if x['stale'] else ''}" for x in out.values()))
    return out


def _disclose(p):
    """季报法定披露截止日。"""
    return pd.Timestamp(p.year + 1, 4, 30) if p.month == 12 else {3: pd.Timestamp(p.year, 4, 30), 6: pd.Timestamp(p.year, 8, 31), 9: pd.Timestamp(p.year, 10, 31)}[p.month]


def calc_stage_scores(df, wk, raw, mt, pend, nature, labels, nat_pub=None) -> dict:
    """八段打分：得分 = 满足条件数 ÷ 有数据的条件数。用人工标注做历史检验，如实输出命中率。"""
    ix = pd.DatetimeIndex(df["date"])
    start = pend["z"].first_valid_index()
    ev = ix[ix >= start]
    ev = ev[::-5][::-1]                                       # 每 5 个交易日一个点，末点为最新日
    F = _stage_features(df, wk, raw, mt, pend, nature, ev)
    rules = _stage_rules()
    S, det = {k: [] for k in STAGES}, None
    for r in F.itertuples():
        det = {}
        for k in STAGES:
            v = [(t, fn(r)) for t, fn in rules[k]]
            ok = [x for _, x in v if x is not None]
            S[k].append(sum(ok) / len(ok) * 100 if len(ok) >= 3 else np.nan)
            det[k] = v
    S = pd.DataFrame(S, index=F.index)
    meta = _stage_meta()
    assert all(len(meta[k]) == len(rules[k]) for k in STAGES), "八段条件与来源登记条数不一致"
    now = next(F.iloc[[-1]].itertuples())
    lab = pd.Series(None, index=S.index, dtype=object)
    for L in labels["stages"]:
        a, b = pd.Timestamp(L["start"]), pd.Timestamp(L["end"]) if L["end"] else S.index[-1]
        lab[(lab.index > a) & (lab.index <= b)] = L["stage"]
    top = S.dropna(how="all").apply(lambda x: list(x.sort_values(ascending=False, kind="stable").index[:2]), axis=1)
    j = pd.DataFrame({"lab": lab, "top": top}).dropna()
    adj = lambda a, b: min((STAGES.index(a) - STAGES.index(b)) % 8, (STAGES.index(b) - STAGES.index(a)) % 8) <= 1
    hit = {"n": len(j), "top1": round(float(np.mean([a == t[0] for a, t in zip(j["lab"], j["top"])])) * 100, 1),
           "top2": round(float(np.mean([a in t for a, t in zip(j["lab"], j["top"])])) * 100, 1),
           "adj": round(float(np.mean([adj(a, t[0]) for a, t in zip(j["lab"], j["top"])])) * 100, 1),
           "by": {k: [int(sum(a == t[0] for a, t in zip(j["lab"], j["top"]) if a == k)), int((j["lab"] == k).sum())] for k in STAGES}}
    vc = j["lab"].value_counts()
    hit["base"], hit["base_stage"] = round(float(vc.iloc[0] / len(j)) * 100, 1), vc.index[0]      # 参照：永远猜最常见那一段
    log(f"[八段] 参照：永远猜第 {hit['base_stage']} 段的命中率为 {hit['base']}%")
    log(f"[八段] 历史检验 {hit['n']} 点：首位命中 {hit['top1']}% · 前二命中 {hit['top2']}% · 相邻一段内 {hit['adj']}% | 分段 {hit['by']}")
    last = S.iloc[-1].sort_values(ascending=False, kind="stable")
    k1, k2 = last.index[:2]
    gap = float(last.iloc[0] - last.iloc[1])
    if gap < 10:
        o = sorted([k1, k2], key=STAGES.index)
        if set(o) == {"I", "VIII"}:
            o = ["VIII", "I"]
        text = f"介于 {o[0]} 与 {o[1]} 之间"
    else:
        text = f"第 {k1} 段"
    man = labels["stage_manual"]
    draft = next((L["stage"] for L in reversed(labels["stages"]) if not L["end"]), None)
    log(f"[八段] 最新 {jdate(S.index[-1])}：{text}（{'，'.join(f'{k} {v:.0f}' for k, v in last.items())}）| 人工结论 {man or '未填'} | 标注初稿 {draft}")
    return {"asof": jdate(S.index[-1]), "dates": [jdate(x) for x in S.index], "hist": {k: _lst(S[k], 0) for k in STAGES},
            "now": {k: jnum(S[k].iloc[-1], 0) for k in STAGES}, "rules": {k: [[t, v, m[0](now), m[1]] for (t, v), m in zip(det[k], meta[k])] for k in STAGES},
            "sources": _stage_sources(df, wk, raw, mt, pend, nature, nat_pub, S.index[-1]),
            "engine": [k1, k2], "gap": round(gap, 1), "text": f"第 {man} 段（人工）" if man else text, "engine_text": text,
            "manual": man, "draft": draft, "final": man or k1, "hit": hit,
            "info": {k: list(v) for k, v in STAGE_INFO.items()}}


def load_fund_nature(wb) -> dict:
    q, s = _rows(wb, "资金属性-季度"), _rows(wb, "资金属性-个股")
    if q is None or s is None:
        return None
    f = pd.DataFrame([r[:12] for r in q[2:]], columns=["p", "cat", "rng", "n", "avg", "up", "dn", "diff", "heavy", "n_all", "up_all", "dn_all"])
    f["p"] = pd.to_datetime(f["p"])
    per = sorted(f["p"].unique())
    cats = list(dict.fromkeys(f["cat"]))
    allr = f[f["rng"] == "全部"]
    pick = lambda cat, col, d=allr: d[d["cat"] == cat].set_index("p")[col].reindex(per)
    out = {"periods": [jdate(x) for x in per], "cats": {c: {"n": int(pick(c, "n").dropna().iloc[-1]), "avg": _lst(pick(c, "avg"), 3),
           "diff": _lst(pick(c, "diff")), "up": _lst(pick(c, "up"), 0), "dn": _lst(pick(c, "dn"), 0)} for c in cats}, "crowd": {}}
    grp = [g for g in dict.fromkeys(f["rng"]) if g not in ("全部", "其他", "未分类")]
    for c in ("公募", "ETF"):
        d = f[f["cat"] == c]
        h = {g: pick(c, "heavy", d[d["rng"] == g]) for g in grp}
        tot = pick(c, "heavy")
        out["crowd"][c] = {g: {"share": _lst(h[g] / tot * 100, 1), "diff": _lst(pick(c, "diff", d[d["rng"] == g]), 1)} for g in grp}
    hd = [_cell_str(x) for x in s[1]]
    g = lambda r, n: r[hd.index(n)] if hd.index(n) < len(r) else None   # 只读模式会截掉行尾空格
    st = [r for r in s[2:] if r[0] and not str(r[0]).endswith(".HK")]
    ind = {}
    for r in st:
        k = _cell_str(g(r, "申万一级")) or "未分类"
        x = ind.setdefault(k, {"n": 0, "dom": {}, "up": {}, "dn": {}, "list": []})
        x["n"] += 1
        a, b, w = _cell_str(g(r, "主导资金")), _cell_str(g(r, "边际资金")), _cell_str(g(r, "边际方向"))
        x["dom"][a] = x["dom"].get(a, 0) + 1
        if w:
            t = x["up"] if w == "增持" else x["dn"]
            t[b] = t.get(b, 0) + 1
        x["list"].append([_cell_str(r[1]), jnum(g(r, "市值(亿)"), 0), a, jnum((g(r, "主导占比") or 0) * 100, 1), b if w else "", w, jnum((g(r, "边际变动") or 0) * 100, 2)])
    for x in ind.values():
        x["list"].sort(key=lambda v: -(v[1] or 0))
    out["industry"] = ind
    out["_diff"] = {c: pd.Series(pick(c, "diff").values, index=[_disclose(pd.Timestamp(p)) for p in per]).dropna().groupby(level=0).last() for c in cats}
    return out


def calc_dept_table(raw, mt, nature, ovs) -> list:
    """五部门资金表：最新值、5 年分位、3 个月变化、对股市的方向（流入/流出/中性）。"""
    d, rows = raw["d"], []

    def add(dept, name, s, unit, sign, nd=2, thr=0.0, chg=3, freq="M", note=""):
        s = s.dropna()
        if len(s) < 6:
            return
        k = {"M": chg, "D": 60, "Q": 1, "H": 1}[freq]
        n5 = {"M": 60, "D": 1210, "Q": 20, "H": 10}[freq]
        x = float(s.iloc[-1]); dv = x - float(s.iloc[-1 - k])
        flow = 0 if abs(dv) <= thr else int(np.sign(dv) * sign)
        rows.append({"dept": dept, "name": name, "v": jnum(x, nd), "unit": unit, "date": jdate(s.index[-1]),
                     "pct": jnum((s.iloc[-n5:] <= x).mean() * 100, 0), "chg": jnum(dv, nd), "flow": flow, "note": note})

    add("央行", "M1−M2 剪刀差", mt["sc"], "%", 1, 1, .2)
    add("央行", "社融存量同比", mt["sf"], "%", 1, 1, .1)
    add("央行", "DR007（20日均）", d["DR007"].dropna().rolling(20).mean(), "%", -1, 2, .05, freq="D")
    add("央行", "商业银行超额备付金率", mt["exc"].dropna(), "%", 1, 2, .05, freq="Q")
    add("金融机构", "两融余额", d["沪深两市:融资融券余额"], "亿元", 1, 0, 200, freq="D")
    add("金融机构", "新成立偏股基金（3个月合计）", mt["fund"].rolling(3).sum(), "亿份", 1, 0, 50)
    if nature:
        for c, lab in (("公募", "公募"), ("ETF", "ETF"), ("保险", "保险")):
            v = nature["cats"][c]; x = v["diff"][-1]
            rows.append({"dept": "金融机构", "name": f"{lab}净增持扩散度", "v": x, "unit": "%", "date": nature["periods"][-1], "pct": None,
                         "chg": jnum(x - v["diff"][-2], 2), "flow": int(np.sign(x)) if abs(x) >= 1 else 0, "note": "前十大股东口径，季度；不等于净流入"})
    rows.append({"dept": "金融机构", "name": "ETF 净流入、私募仓位、险资权益比例", "v": None, "unit": "", "date": "", "pct": None, "chg": None, "flow": None, "note": "暂缺：未找到可用序列"})
    add("企业", "高管净增减持（3个月合计）", mt["ins"].rolling(3).sum(), "亿元", 1, 1, 20, note="只含内部人，不等于全部产业资本")
    add("企业", "IPO 首发金额（3个月合计）", mt["ipo"].rolling(3).sum(), "亿元", -1, 0, 50, note="抽资方向：上升为流出")
    add("居民", "沪市新增开户", mt["acct"].rolling(3).mean(), "万户", 1, 1, 10, note="3 个月均值")
    add("居民", "住户存款 ÷ A股总市值", mt["depr"], "倍", 1, 2, .03, note="上升表示潜在弹药变多，不等于已入市")
    rows[-1]["flow"] = 0
    if ovs:
        add("海外", "净结汇率（6个月）", mt["settle"], "%", 1, 1, 1, note="结售汇顺差 ÷ 货物贸易结汇金额，看方向")
        add("海外", "外汇占款（3个月增减）", mt["fxr"].rolling(3).sum(), "亿元", 1, 0, 50)
        rows[-1]["flow"] = int(np.sign(rows[-1]["v"])) if abs(rows[-1]["v"]) > 50 else 0
    add("海外", "QFII/RQFII 净流入", raw["m"]["QFII及RQFII渠道净流入"], "亿美元", 1, 0, 0, freq="H", note="半年度为主，有缺期")
    rows[-1]["flow"] = int(np.sign(rows[-1]["v"]))
    if nature:
        v = nature["cats"]["外资"]; x = v["diff"][-1]
        rows.append({"dept": "海外", "name": "外资净增持扩散度", "v": x, "unit": "%", "date": nature["periods"][-1], "pct": None,
                     "chg": jnum(x - v["diff"][-2], 2), "flow": int(np.sign(x)) if abs(x) >= 1 else 0, "note": "前十大股东口径，季度"})
    hk = raw["d"]["港股通:累计净买入"].dropna().resample("QE").last().diff()
    if len(hk.dropna()) > 2:
        x = float(hk.iloc[-1])
        rows.append({"dept": "海外", "name": "港股通南向净买入（本季）", "v": jnum(x, 0), "unit": "亿港元", "date": jdate(raw["d"]["港股通:累计净买入"].last_valid_index()),
                     "pct": None, "chg": jnum(x - float(hk.iloc[-2]), 0), "flow": -1 if x > 300 else 0, "note": "内地资金流向港股，对 A股是分流"})
    return rows


def calc_overseas_chain(raw, mt, ix) -> dict:
    """美元/美债 → 中美利差 → 人民币 → 持汇综合收益 → 结汇 → 外汇占款；旁支美债 → 纳指。
    持汇综合收益 ≈ 美债10Y − 中债10Y − 近12个月人民币升值幅度（10Y 近似，只看方向）。"""
    d = raw["d"]
    ax = ix[ix >= "2015-01-05"]
    al = lambda s: s.dropna().reindex(s.dropna().index.union(ax)).ffill(limit=12).reindex(ax)
    us, cn, fx, dxy, nq = al(d["美国:国债收益率:10年"]), al(raw["cn10"]), al(d["中间价:美元兑人民币"]), al(d["美国:美元指数"]), al(d["纳斯达克综合指数"])
    sp = us - cn
    prev = fx.copy(); prev.index = prev.index + pd.DateOffset(years=1)
    prev = prev[~prev.index.duplicated()].reindex(prev.index.union(ax).unique()).ffill().reindex(ax)
    app = (prev / fx - 1) * 100                              # 人民币近 12 个月升值幅度
    carry = sp - app
    full = {"spread": sp, "carry": carry}
    sp, carry = sp.dropna(), carry.dropna()                   # 美债停更时，以最后一个有效日为准
    ld = lambda *k: min(raw["cn10"].last_valid_index() if x == "cn" else d[x].last_valid_index() for x in k)
    U, FX = "美国:国债收益率:10年", "中间价:美元兑人民币"
    j = pd.concat([d["纳斯达克综合指数"], d["美国:国债收益率:10年"]], axis=1).dropna()
    j = j[j.index >= "2015-01-01"]
    r1, r2 = j.iloc[:, 0].pct_change(), j.iloc[:, 1].diff()
    pk = []
    y = d["美国:国债收益率:10年"].dropna(); n = d["纳斯达克综合指数"].dropna()
    for lab, a, b in (("2000", "1999-10-01", "2000-12-31"), ("2007", "2006-10-01", "2008-06-30"), ("2026", "2026-01-01", None)):
        seg = y[a:b]
        t0 = seg.idxmax(); base = n[:t0]
        i0 = len(base) - 1
        s = n.iloc[max(0, i0 - 250): i0 + 251] / n.iloc[i0] * 100
        pk.append({"name": lab, "date": jdate(t0), "y": jnum(seg.max()), "x0": -min(i0, 250), "v": _lst(s, 1)})
    log("[海外] 美债10Y 高点：" + "，".join(f"{p['name']} {p['date']} {p['y']}%" for p in pk))
    m = mt[mt.index >= "2015-01-31"]

    def node(name, s, unit, nd, up_good, thr, freq="D", desc="", level=None, src=()):
        s = s.dropna(); k = 60 if freq == "D" else 3
        x, dv = float(s.iloc[-1]), float(s.iloc[-1] - s.iloc[-1 - k])
        g = (int(np.sign(dv)) if abs(dv) > thr else 0) * (1 if up_good else -1)
        if level is not None:
            g = level(x, dv)
        return {"name": name, "v": jnum(x, nd), "unit": unit, "chg": jnum(dv, nd), "date": jdate(min(ld(*src), s.index[-1]) if src else s.index[-1]), "wind": g, "desc": desc}

    nodes = [node("美元指数", dxy, "", 1, False, 1, desc="走强压制成长", src=("美国:美元指数",)),
             node("美债10Y", us, "%", 2, False, .1, desc="成长的贴现率锚", src=(U,)),
             node("中美利差", sp, "%", 2, False, .1, desc="越高越倾向持有美元", src=(U, "cn")),
             node("人民币近12月升值", app, "%", 1, True, .5, desc="升值预期推动结汇", src=(FX,)),
             node("持汇综合收益", carry, "%", 2, False, .2, desc="＞0 倾向持汇，＜0 加快结汇", level=lambda x, dv: -int(np.sign(x)) if abs(x) > .3 else 0, src=(U, "cn", FX)),
             node("6个月净结汇率", mt["settle"], "%", 1, True, 1, "M", "企业结汇快慢（自算口径）"),
             node("外汇占款3月增减", mt["fxr"].rolling(3).sum(), "亿元", 0, True, 0, "M", "可跨境资金的水位", level=lambda x, dv: int(np.sign(x)) if abs(x) > 50 else 0),
             node("纳斯达克", nq, "点", 0, True, 500, desc="全球风险偏好", src=("纳斯达克综合指数",))]
    q = fx.iloc[-121:]                                        # 约两个季度
    dep6 = (float(fx.iloc[-1]) / float(q.iloc[0]) - 1) * 100
    c60 = carry.iloc[-60:]
    sp_pct = float((sp.dropna().iloc[-726:] <= sp.iloc[-1]).mean() * 100)
    pi = mt["pinv"].dropna()
    fx3 = mt["fxr"].rolling(3).sum().dropna()
    st = mt["settle"].dropna()
    sig = [{"name": "汇率横盘或小幅贬值 1–2 个季度，且持汇综合收益回到 0 以上", "ok": bool(-1 <= dep6 <= 4 and carry.iloc[-1] > 0 and (c60 > 0).mean() > .5),
            "ev": f"近两季美元兑人民币 {dep6:+.1f}%，持汇综合收益 {carry.iloc[-1]:+.2f}%"},
           {"name": "中美利差维持高位", "ok": bool(sp_pct >= 70), "ev": f"利差 {sp.iloc[-1]:.2f}%，3 年 {sp_pct:.0f} 分位"},
           {"name": "民间投资未恢复", "ok": bool(pi.iloc[-1] < 0), "ev": f"累计同比 {pi.iloc[-1]:.1f}%（{jdate(pi.index[-1])[:7]}）"},
           {"name": "净结汇率下降，且外汇占款不再增加", "ok": bool(st.iloc[-1] < st.iloc[-4] and fx3.iloc[-1] <= 0),
            "ev": f"净结汇率 3 个月 {st.iloc[-1] - st.iloc[-4]:+.1f}pct，外汇占款 3 个月 {fx3.iloc[-1]:+.0f} 亿"}]
    k = sum(x["ok"] for x in sig)
    log(f"[海外] 持汇综合收益 {carry.iloc[-1]:+.2f}% | 净结汇率 {st.iloc[-1]:.1f}% | 四个确认信号 {k}/4")
    return {"dates": [jdate(x) for x in ax], "spread": _lst(full["spread"]), "fx": _lst(fx, 4), "app": _lst(app), "carry": _lst(full["carry"]), "us10": _lst(us), "dxy": _lst(dxy, 1),
            "m_dates": [jdate(x) for x in m.index], "settle": _lst(m["settle"], 1), "fxr": _lst(m["fxr"], 0),
            "us_dates": [jdate(x) for x in j.index], "nq": _lst(j.iloc[:, 0], 0), "us_y": _lst(j.iloc[:, 1]),
            "c60": _lst(r1.rolling(60).corr(r2)), "c252": _lst(r1.rolling(252).corr(r2)), "peaks": pk,
            "nodes": nodes, "signals": sig, "n_sig": k,
            "verdict": "四个信号齐备：企业重新转向持汇，压制成长" if k == 4 else f"{k}/4 个信号成立：" + ("接近转向持汇" if k == 3 else "尚未形成持汇压制")}


def _ratio_gv(wb):
    g = STYLE_GROUPS[0]; rec = []
    for r in wb["A股风格"].iter_rows(min_row=5, values_only=True):
        d = r[g["date_col"]] if len(r) > g["value_col"] else None
        a, b = (r[g["grow_col"]], r[g["value_col"]]) if hasattr(d, "year") else (None, None)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a > 0 and b > 0:
            rec.append((pd.Timestamp(d), a / b))
    s = pd.Series(dict(rec)).sort_index()
    return s / s.iloc[0]


def calc_mainline(sec, close, gv, mt) -> dict:
    """季度主线：近两季超额收益前 5 的行业中，≥3 个同属一类、且与上季前 5 重合 ≥2 个，才算有明确主线。"""
    P, grp = sec
    Q = list(P.index)
    grp = {k: grp.get(k, "其他") for k in P.columns}
    at = lambda s: s.reindex(s.index.union(Q)).ffill().reindex(Q)
    b, g = at(close), at(gv)
    ex2 = (P / P.shift(2) - 1).sub(b / b.shift(2) - 1, axis=0) * 100
    ex1 = (P / P.shift(1) - 1).sub(b / b.shift(1) - 1, axis=0) * 100
    ppi = _asof(mt["ppi"].rolling(3, min_periods=1).mean(), pd.DatetimeIndex(Q))
    ppi6 = _asof(mt["ppi"].rolling(3, min_periods=1).mean().diff(6), pd.DatetimeIndex(Q))
    out, prev = [], None
    for i in range(2, len(Q)):
        top = list(ex2.iloc[i].dropna().sort_values(ascending=False).index[:5])
        cnt = {}
        for x in top:
            if grp[x] != "其他":
                cnt[grp[x]] = cnt.get(grp[x], 0) + 1
        k, v = max(cnt.items(), key=lambda z: z[1])
        ov = len(set(top) & set(prev)) if prev else 0
        line = k if v >= 3 and ov >= 2 else None
        up = bool(ppi6.iloc[i] > 0)
        style = {"科技成长": "成长", "周期资源": "周期主线", "消费医药": "消费主线", "金融红利": "红利/质量"}.get(line) or ("顺周期" if up else "红利/质量")
        out.append({"q": jdate(Q[i]), "top": [[x, grp[x], jnum(ex2.iloc[i][x], 1)] for x in top], "lead": [x for x in ex1.iloc[i].dropna().sort_values(ascending=False).index[:3]],
                    "major": [k, v], "overlap": ov, "line": line, "ppi_up": up, "ppi": jnum(ppi.iloc[i], 1), "style": style,
                    "gv": jnum((g.iloc[i] / g.iloc[i - 1] - 1) * 100, 1), "gv2": jnum((g.iloc[i] / g.iloc[i - 2] - 1) * 100, 1)})
        prev = top
    win = lambda L, key="gv2": [sum(1 for x in L if x[key] is not None and x[key] > 0), sum(1 for x in L if x[key] is not None)]
    nxt = [dict(gv=out[i + 1]["gv"]) for i in range(len(out) - 1) if out[i]["line"] == "科技成长"]
    st = {"all": win(out), "tech": win([x for x in out if x["line"] == "科技成长"]), "notech": win([x for x in out if x["line"] != "科技成长"]),
          "loose": win([x for x in out if sum(t[1] == "科技成长" for t in x["top"]) >= 2]),       # 事后加的对照口径，不参与判定
          "loose_no": win([x for x in out if sum(t[1] == "科技成长" for t in x["top"]) < 2]), "tech_next": win(nxt, "gv")}
    log(f"[主线] {len(out)} 季，有主线 {sum(1 for x in out if x['line'])} 季；科技主线时成长跑赢 {st['tech'][0]}/{st['tech'][1]}，其余 {st['notech'][0]}/{st['notech'][1]}，全部 {st['all'][0]}/{st['all'][1]}；放宽为前五含≥2个科技行业 {st['loose'][0]}/{st['loose'][1]}，其余 {st['loose_no'][0]}/{st['loose_no'][1]}；科技主线的下一季 {st['tech_next'][0]}/{st['tech_next'][1]}")
    return {"quarters": out, "stat": st, "groups": grp}


# ================================================================ 投资体系（2026-12-27）：① 仓位与方向 → ② 八段 → ③ 风格
# 仓位只看估值，方向只看三因素，两者分开判定；八段与风格在其下细化。
# 估值分 → 参考仓位的换算点（指标值, 仓位%），中间线性插值。权重与换算点可在此修改。
POS_RULES = {
    "erp": ("A股 ERP（3 年滚动 z）", "n0", .50, [(-1.5, 10), (0, 50), (1.5, 90)]),
    "anchor": ("五年之锚偏离度", "m1", .20, [(-20, 90), (0, 65), (10, 45), (20, 20)]),
    "fund": ("偏股基金三年滚动年化", "m4", .20, [(-10, 90), (0, 75), (10, 55), (20, 30), (30, 10)]),
    "rsi": ("万得全A 周线 RSI", "m3", .10, [(25, 85), (35, 65), (50, 50), (65, 40), (75, 25)]),
}
POS_FLOOR = 60                    # 偏股型基金产品的仓位下限（%）。三项都不利时降到下限，并改为只持有防御名单
MAIN_LO, MAIN_N = 5.0, 3          # LOGBIAS > 5 视为处在趋势中；≥3 个才算有明确产业趋势
US_WIN, US_THR = 120, .10         # 美债 10Y 看近 120 个交易日变动，±0.1 个百分点以内算中性
FUND_STYLE = [                    # 资金 → 偏好（PPT 第 7、18、26 页）
    ("公募基金", "产业趋势、业绩增速最快的方向", "2020–2021.02 明星公募入市，核心资产抱团", "成长"),
    ("外资", "核心资产与质量龙头；进出受美债和汇率左右", "2016–2020 质量风格；2021–2024 退潮，核心资产陨落", "质量"),
    ("保险", "红利、银行等低波动蓝筹，锁仓时间长", "2024.02–09 国家队与险资托底，银行红利抱团", "红利价值"),
    ("ETF", "宽基托底，或主题 ETF 助推硬科技", "2024.02–09 宽基托底；2024.09–2026.06 主题 ETF 推 AI", "宽基/主题"),
    ("两融与散户", "小微盘与主题，快进快出", "2014–2015 杠杆牛；2024.09–2026.06 AI 与小微盘", "小盘主题"),
]


def _card(state, close, order):
    """历史成绩单：某状态出现后 242 个交易日的表现。独立段 = 间隔超过 120 天才算新的一次。"""
    c = close
    fwd, half = (c.shift(-242) / c - 1) * 100, (c.shift(-120) / c - 1) * 100
    v = c.to_numpy()
    dd = pd.Series([v[i:i + 243].min() / v[i] - 1 for i in range(len(v))], index=c.index) * 100
    st, out = state.reindex(c.index), []
    base = fwd[st.notna()].dropna()                           # 与各档同一时期，才能比较
    for k in order:
        ix = st.index[st == k]
        f = fwd.reindex(ix).dropna()
        h = half.reindex(f.index)
        ep = int((pd.Series(f.index).diff().dt.days > 120).sum()) + 1 if len(f) else 0
        out.append({"k": k, "n": len(f), "ep": ep, "win": jnum((f > 0).mean() * 100, 0) if len(f) else None,
                    "med": jnum(f.median(), 1) if len(f) else None, "dd": jnum(dd.reindex(f.index).median(), 1) if len(f) else None,
                    "hw": jnum((h > 0).mean() * 100, 0) if len(f) else None, "hm": jnum(h.median(), 1) if len(f) else None})
    out.append({"k": f"同期全部时间（{base.index[0].year} 年起）", "n": len(base), "ep": None, "win": jnum((base > 0).mean() * 100, 0), "med": jnum(base.median(), 1), "dd": jnum(dd.reindex(base.index).median(), 1),
                "hw": jnum((half.reindex(base.index) > 0).mean() * 100, 0), "hm": jnum(half.reindex(base.index).median(), 1)})
    return out


def _band(x):
    lo = int(min(max(x, 0), 99.9) // 20) * 20
    return lo, lo + 20


BANDS = ["80–100%", "60–80%", "40–60%", "20–40%", "0–20%"]


def calc_position(df, wk, fund, pend) -> dict:
    c = df.set_index("date")["close"]
    ix = c.index
    al = lambda s, n: s.dropna().reindex(s.dropna().index.union(ix)).ffill(limit=n).reindex(ix)
    anchor = ((c / df.set_index("date")["ma1250"] - 1) * 100).where(np.arange(len(c)) >= 1000)      # 锚不足 4 年时不用
    w = pd.Series(wk["rsi"].values, index=wk.index)
    w.index = [t if t <= ix[-1] else ix[-1] for t in w.index]
    X = pd.DataFrame({"erp": al(pend["z"], 8), "anchor": anchor, "fund": al(fund.set_index("date")["rolling3y"], 8), "rsi": al(w, 8)})
    Sc = pd.DataFrame({k: np.interp(X[k], [p[0] for p in r[3]], [p[1] for p in r[3]]) for k, r in POS_RULES.items()}, index=ix).where(X.notna())
    W = pd.Series({k: r[2] for k, r in POS_RULES.items()})
    has = Sc.notna().mul(W, axis=1).sum(axis=1)
    tot = (Sc.mul(W, axis=1).sum(axis=1) / has).where(Sc["erp"].notna() & (has >= .7))
    band = tot.map(lambda v: None if v != v else "{}–{}%".format(*_band(v)))
    lab = {"erp": lambda v: f"z = {v:+.2f}", "anchor": lambda v: f"{v:+.1f}%", "fund": lambda v: f"{v:+.1f}%", "rsi": lambda v: f"{v:.1f}"}
    word = lambda s: "很便宜" if s >= 80 else "偏便宜" if s >= 60 else "中性" if s >= 40 else "偏贵" if s >= 20 else "很贵"
    items = []
    for k, (nm, ch, wt, _) in POS_RULES.items():
        x, sc = X[k].iloc[-1], Sc[k].iloc[-1]
        items.append({"k": k, "name": nm, "chart": ch, "w": int(wt * 100), "v": lab[k](x) if x == x else "缺", "s": jnum(sc, 0), "word": word(sc) if sc == sc else "缺"})
    t = tot.dropna()
    lo, hi = _band(t.iloc[-1])
    wk5 = t[::-5][::-1]
    log(f"[仓位] 估值分 {t.iloc[-1]:.0f} → 参考仓位 {lo}–{hi}%（" + "，".join(f"{i['name']} {i['v']} {i['word']}" for i in items) + "）")
    return {"score": jnum(t.iloc[-1], 0), "lo": lo, "hi": hi, "word": word(t.iloc[-1]), "items": items, "prev": jnum(t.iloc[-21], 0) if len(t) > 21 else None, "asof": jdate(t.index[-1]),
            "dates": [jdate(x) for x in wk5.index], "hist": _lst(wk5, 0), "card": _card(band, c, BANDS), "_tot": tot, "_X": X}


def ppi_trend(s) -> dict:
    """PPI 看趋势：离开近 12 个月高点 ≥0.3 个百分点且最近一个月在降 = 见顶回落；反之见底回升。"""
    s = s.dropna()
    w, x, d1 = s.iloc[-12:], float(s.iloc[-1]), float(s.iloc[-1] - s.iloc[-2])
    hi, lo = w.idxmax(), w.idxmin()
    if x <= w.max() - .3 and d1 < 0:
        k = 0
        while k + 2 <= len(s) and s.iloc[-1 - k] < s.iloc[-2 - k]:
            k += 1
        return {"v": -1, "word": "见顶回落", "ev": f"PPI 同比 {x:.1f}%，已从 {hi.year}-{hi.month:02d} 的 {w.max():.1f}% 回落（连续 {k} 个月下降）"}
    if x >= w.min() + .3 and d1 > 0:
        return {"v": 1, "word": "回升", "ev": f"PPI 同比 {x:.1f}%，高于 {lo.year}-{lo.month:02d} 的低点 {w.min():.1f}%，仍在上行"}
    return {"v": 0, "word": "走平", "ev": f"PPI 同比 {x:.1f}%，方向不明"}


def calc_direction(fac, mt, pend, close) -> dict:
    g = pd.DataFrame({k: fac[k] for k in ("erp", "liq", "prof")}, index=pd.to_datetime(fac["dates"]))
    good = (g == 1).sum(axis=1).where((g != 0).all(axis=1)).dropna()
    good.index = good.index + pd.Timedelta(days=PUB_LAG)
    name = {3: "3 个好", 2: "2 个好", 1: "1 个好（两项不利）", 0: "0 个好（三项不利）"}
    gd = good.reindex(good.index.union(close.index)).ffill(limit=25).reindex(close.index)
    d = gd.map(lambda v: name.get(v) if v == v else None)
    n, b = fac["good"], fac["bad"]
    txt = ("大概率上涨" if n >= 2 else "趋势性下跌" if b == 3 else "没有趋势性上涨动力" if b == 2 else "信号不足")
    L = lambda s: float(s.dropna().iloc[-1])
    D = lambda s, k=6: float(s.dropna().iloc[-1] - s.dropna().iloc[-1 - k])
    m1, bci = mt["m1"].rolling(3, min_periods=1).mean(), mt["bci"].rolling(3, min_periods=2).mean()
    p, pt, bv = pend.iloc[-1], ppi_trend(mt["ppi"]), fac["now"]["prof"]
    parts = [
        {"k": "erp", "name": "风险溢价", "v": fac["now"]["erp"], "chart": "n0", "ev": [
            f"3 年滚动 z = {p['z']:+.2f}；上次触及{'便宜' if p['state'] > 0 else '昂贵'}极是 {jdate(p['pole']) if p['pole'] is not None else '-'}，现在正向{'昂贵' if p['state'] > 0 else '便宜'}一侧摆动"]},
        {"k": "liq", "name": "社会流动性", "v": fac["now"]["liq"], "chart": "k4", "ev": [f"M1 同比（3 个月均值）{L(m1):.1f}%，较 6 个月前 {D(m1):+.1f}pct", f"社融存量同比 {L(mt['sf']):.1f}%，较 6 个月前 {D(mt['sf']):+.1f}pct"]},
        {"k": "prof", "name": "企业盈利", "v": fac["now"]["prof"], "chart": "k10", "ev": [f"BCI 利润前瞻 {L(mt['bci']):.1f}（50 为荣枯线）；3 个月均值 {L(bci):.1f}，较 6 个月前 {D(bci):+.1f}（判定依据）", pt["ev"] + "（前瞻提示，不单独计票）"]},
    ]
    i = max(0, len(good) - 2)
    log(f"[方向] {n} 好 {b} 坏 → 未来一年{txt}")
    return {"good": n, "bad": b, "verdict": txt, "parts": parts, "ppi": pt, "split": f"盈利按利润前瞻判为{'好' if bv > 0 else '坏'}，但 PPI 正在{pt['word']}，方向相反" if pt["v"] * bv < 0 else None, "prev": int(good.iloc[i]) if len(good) else None, "card": _card(d, close, [name[k] for k in (3, 2, 1, 0)]), "_n": gd}


def calc_style_system(raw, ovs, nature, ind, sectors, odds, mt, gv, ml, labels) -> dict:
    """风格：资金是基础，两大判定是核心。① 产业趋势（公募定价）② 美债 10Y（外资定价）。"""
    tm = AUX.get("theme")
    grp = {str(a).strip(): str(b).strip() for a, b in zip(tm.iloc[:, 0], tm.iloc[:, 1])} if tm is not None else {}
    di = int(np.argmax(pd.to_datetime(ind["dates"])))
    rows = sorted([(r[di], n) for n, r in zip(ind["names"], ind["values"]) if r[di] is not None], reverse=True)
    main = [[n, v, grp.get(n, "未分类")] for v, n in rows if v > MAIN_LO]
    cnt = {}
    for _, _, g in main:
        cnt[g] = cnt.get(g, 0) + 1
    lead = max(cnt, key=cnt.get) if cnt else None
    sm = next((x for x in sectors if "半导体" in x["name"]), None)
    sd = pd.Series(sm["dev"], index=pd.to_datetime(sm["dates"]), dtype=float).dropna() * 100
    s_now, s_avg = float(sd.iloc[-1]), float(sd.iloc[-20:].mean())
    s_up = s_now > 0 and s_avg > 0
    trend = "yes" if len(main) >= MAIN_N else "bud" if main and s_up else "no"
    top3 = "、".join(f"{n} {v:+.1f}" for v, n in rows[:3])
    us = pd.Series(ovs["us10"], index=pd.to_datetime(ovs["dates"]), dtype=float).dropna()
    dus = float(us.iloc[-1] - us.iloc[-1 - US_WIN])
    rate = "down" if dus <= -US_THR else "up" if dus >= US_THR else "flat"
    ma = gv.rolling(242).mean()
    g1 = (odds or {}).get("g1") or {}
    # 资金：谁在加、谁在减
    nd = lambda c: nature["cats"][c]["diff"][-1] if nature else None
    mg = raw["d"]["沪深两市:融资融券余额"].dropna()
    m60 = float(mg.iloc[-1] / mg.iloc[-61] - 1) * 100
    f3 = mt["fund"].dropna().rolling(3).sum().dropna()
    fp = float((f3.iloc[-36:] <= f3.iloc[-1]).mean() * 100)
    sg = lambda v, t=1: 0 if v is None or abs(v) < t else int(np.sign(v))
    qd = nature["periods"][-1] if nature else ""
    val = {"公募基金": (sg(nd("公募")), f"净增持扩散度 {nd('公募'):+.1f}%；新发偏股基金处 3 年 {fp:.0f} 分位" if nature else "缺", "k12"),
           "外资": (sg(nd("外资")), f"净增持扩散度 {nd('外资'):+.1f}%" if nature else "缺", "k12"), "保险": (sg(nd("保险")), f"净增持扩散度 {nd('保险'):+.1f}%" if nature else "缺", "k12"),
           "ETF": (sg(nd("ETF")), f"净增持扩散度 {nd('ETF'):+.1f}%" if nature else "缺", "k12"), "两融与散户": (sg(m60, 3), f"两融余额 60 日 {m60:+.1f}%", "k6")}
    funds = [{"name": n, "pref": p, "case": c, "style": st, "flow": val[n][0], "ev": val[n][1], "chart": val[n][2], "date": jdate(mg.index[-1]) if n == "两融与散户" else qd} for n, p, c, st in FUND_STYLE]
    fl = {x["name"]: x["flow"] for x in funds}
    buy, sell = [x["name"] for x in funds if x["flow"] > 0], [x["name"] for x in funds if x["flow"] < 0]
    if trend == "yes" and lead == "科技成长":
        style, why = "成长", "产业趋势明确且以科技为主，由公募定价" + ("；美债上行是逆风，波动会加大" if rate == "up" else "")
    elif trend == "yes":
        style = {"周期资源": "周期", "消费医药": "消费", "金融红利": "价值红利"}.get(lead, "均衡")
        why = f"趋势明确，但集中在{lead}，不是成长"
    elif rate == "down":
        style, why = "偏成长", "没有产业趋势，但美债下行，外资定价有利于成长与质量龙头"
    elif rate == "up":
        style, why = "价值红利", "没有产业趋势，美债上行压制成长估值"
    elif fl["保险"] > 0 and (fl["公募基金"] < 0 or fl["外资"] < 0):
        style, why = "价值红利", "没有产业趋势，美债方向不明；在加仓的是保险，公募或外资在减仓"
    elif fl["公募基金"] > 0 and fl["外资"] >= 0:
        style, why = "偏成长", "没有产业趋势，美债方向不明；公募在加仓"
    else:
        style, why = "均衡", "没有产业趋势，美债与资金都没有给出方向"
    # 定价权：有产业趋势在公募；没有时美债有方向则在外资；都没有才看谁是边际买家
    act = {1: "在加仓", -1: "在减仓", 0: "没有明显动作"}
    if trend == "yes":
        pricer, pw = "公募基金", f"产业趋势成立，由公募决定价格（公募{act[fl['公募基金']]}）"
    elif rate != "flat":
        pricer, pw = "外资", f"没有产业趋势，美债{'上行' if rate == 'up' else '下行'}，外资{act[fl['外资']]}，{'压制成长估值' if rate == 'up' else '有利于成长与质量龙头'}"
    elif buy:
        pricer, pw = "、".join(buy), "没有产业趋势，美债也没有方向，由正在加仓的资金决定价格"
    else:
        pricer, pw = "暂无主导", "没有产业趋势，美债没有方向，也没有资金明显加仓"
    take = [x for x in buy if x not in pricer]
    if take:
        pw += f"；在承接的是{'、'.join(take)}"
    gvup = bool(gv.iloc[-1] > ma.iloc[-1])
    lean = 1 if "成长" in style else -1 if style == "价值红利" else 0
    warn = []
    if lean > 0 and not gvup:
        warn.append("成长/价值比值仍在 242 日均线之下，行情还没有确认成长")
    if lean < 0 and gvup:
        warn.append("成长/价值比值仍在 242 日均线之上，行情还没有转向价值")
    pc = g1.get("last_pct")
    if pc is not None and lean < 0 and pc <= 10:
        warn.append(f"成长相对价值的 40 日收益差已在 {pc:.0f} 分位，价值短期偏拥挤")
    if pc is not None and lean > 0 and pc >= 90:
        warn.append(f"成长相对价值的 40 日收益差已在 {pc:.0f} 分位，成长短期偏拥挤")
    if nature:
        cs = nature["crowd"]["公募"]["科技成长"]["share"]
        rk = float(np.mean([x <= cs[-1] for x in cs]) * 100)
        if rk >= 80:
            warn.append(f"公募重仓的公司里科技成长占 {cs[-1]:.0f}%，处 2021 年以来 {rk:.0f} 分位，仓位拥挤，回撤时弹性大")
    # 成绩单：美债 120 日方向 → 之后 60 日成长跑赢价值的比例
    d120 = us.diff(US_WIN).reindex(gv.index)
    fw, now = (gv.shift(-60) / gv - 1) * 100, (gv / gv.shift(US_WIN) - 1) * 100
    rc = []
    for k, m in (("美债下行", d120 <= -US_THR), ("美债持平", d120.abs() < US_THR), ("美债上行", d120 >= US_THR)):
        a, b = fw[m].dropna(), now[m].dropna()
        rc.append({"k": k, "n": len(a), "ep": int((pd.Series(a.index).diff().dt.days > 60).sum()) + 1 if len(a) else 0, "same": jnum((b > 0).mean() * 100, 0), "win": jnum((a > 0).mean() * 100, 0), "med": jnum(a.median(), 1)})
    x20 = sd.rolling(20).mean().dropna()
    gg = ((gv / gv.shift(20) - 1) * 100).reindex(x20.index)
    tc = [{"k": k, "n": int(m.sum()), "same": jnum((gg[m].dropna() > 0).mean() * 100, 0), "med": jnum(gg[m].median(), 1)} for k, m in (("半导体在均线上方", x20 > 0), ("半导体在均线下方", x20 <= 0))]
    man = labels["style_manual"]
    log(f"[风格] 产业趋势 {trend}（>5 的主题 {len(main)} 个，半导体偏离 {s_now:+.1f}/20日均 {s_avg:+.1f}）| 美债120日 {dus:+.2f} {rate} | 定价权 {pricer} | 加仓 {buy} 减仓 {sell} → {style} | 人工 {man or '未填'}")
    dv = raw["div_idx"]
    return {"style": man or style, "engine": style, "manual": man, "why": why, "asof": jdate(gv.index[-1]), "trend": trend, "main": main, "lead": lead, "top3": top3, "log_date": ind["dates"][di],
            "semi": {"now": jnum(s_now, 1), "avg": jnum(s_avg, 1), "up": s_up, "date": jdate(sd.index[-1])}, "rate": rate, "dus": jnum(dus), "us": jnum(us.iloc[-1]), "us0": jnum(us.iloc[-1 - US_WIN]), "us_date": jdate(raw["d"]["美国:国债收益率:10年"].last_valid_index()),
            "pricer": pricer, "pricer_why": pw, "funds": funds, "buy": buy, "sell": sell, "gvup": gvup, "gv_now": jnum(gv.iloc[-1], 3), "gv_ma_now": jnum(ma.iloc[-1], 3), "odds": pc, "warn": warn, "rate_card": rc, "trend_card": tc,
            "dates": [jdate(x) for x in gv.index], "gv": _lst(gv, 3), "gv_ma": _lst(ma, 3), "quarters": ml["quarters"], "stat": ml["stat"],
            "labels": labels["style"], "crowd": nature["crowd"] if nature else None, "crowd_p": nature["periods"] if nature else None, "_div": dv}


def calc_system(pos, dr, stg, reg, pend, close) -> dict:
    """总结论：一句话、分歧、改变判断的触发条件、较一个月前的变化。"""
    edge = "上沿" if dr["good"] >= 2 else "下沿" if dr["bad"] >= 2 else "中间"
    lo, hi = pos["lo"], pos["hi"]
    # 仓位与方向合看：估值分 60 以上算便宜，三因素 2 个以上好算方向向上
    tot, gd = pos.pop("_tot"), dr.pop("_n")
    nm = lambda t, g: ("估值便宜" if t >= 60 else "估值不便宜") + "，" + ("方向向上" if g >= 2 else "没有趋势" if g == 1 else "三项不利")
    cb = pd.Series([nm(t, g) if t == t and g == g else None for t, g in zip(tot, gd)], index=tot.index)
    combo = {"now": nm(pos["score"], dr["good"]), "card": _card(cb, close, [nm(a, b) for a in (60, 0) for b in (2, 1, 0)])}
    act = {"上沿": "趋势条件具备，可以取区间上沿", "下沿": "缺少趋势动力，取区间下沿、分批进场，不追涨", "中间": "方向信号不足，取区间中部"}[edge]
    if lo <= 20 and edge == "上沿":
        act = "趋势仍在但估值已贵，可以持有，不再加仓"
    guard = dr["bad"] == 3                                     # 极度防御：三项都不利
    f = POS_FLOOR
    if guard:
        run = f"{max(f, lo)}%"
        act = f"三项都不利，仓位降到{'产品下限 ' if lo <= f else '区间下沿 '}{run}，只持有防御名单里的大票"
    elif hi <= f:
        run = f"{f}%"
        act = f"估值对应 {lo}–{hi}%，不高于产品下限，按 {f}% 执行"
    else:
        run = f"{max(f, lo)}–{hi}%"
    st = stg["final"]
    k = STAGES.index(st)
    nx = STAGES[(k + 1) % 8]
    head = f"估值{pos['word']}，{'未来一年' + dr['verdict'] if dr['good'] >= 2 or dr['bad'] == 3 else dr['verdict']}"
    con = []
    if pos["score"] >= 60 and dr["good"] < 2:
        con.append("估值偏便宜，但三因素全部不利：便宜，但下跌可能还没结束" if dr["bad"] == 3 else "估值支持较高仓位，但三因素没有给出上涨动力：便宜不等于马上涨")
    if pos["score"] < 40 and dr["good"] >= 2:
        con.append("三因素向好，但估值已贵：上涨可能延续，安全边际不足")
    up_stage = st in ("I", "II", "III", "IV")
    if up_stage != (dr["good"] >= 2):
        con.append(f"八段判为第 {st} 段（{'升' if up_stage else '杀'}估值），与三因素的方向不一致")
    if stg["gap"] < 10:
        con.append(f"八段前两名只差 {stg['gap']:.0f} 分（{stg['engine_text']}）")
    if dr["split"]:
        con.append(dr["split"])
    p = pend.iloc[-1]
    tr = []
    if p["state"] < 0:
        t = p["mean"] + POLE * p["sd"]
        tr.append({"t": f"ERP 升到 {t:.2f}% 以上（现 {p['erp']:.2f}%）", "e": "风险溢价转好" + ("，三因素变成 2 个好，方向转为大概率上涨" if dr["good"] == 1 else "，退出极度防御" if dr["bad"] == 3 else "")})
    else:
        t = p["mean"] - POLE * p["sd"]
        tr.append({"t": f"ERP 降到 {t:.2f}% 以下（现 {p['erp']:.2f}%）", "e": "风险溢价由好转坏"})
    for q in dr["parts"][1:]:
        nm, bad = ("M1、社融增速", "社会流动性") if q["k"] == "liq" else ("BCI 利润前瞻（3 个月均值）", "企业盈利"), q["v"] < 0
        tr.append({"t": f"{nm[0]}{'重新高于' if bad else '低于'} 6 个月前", "e": f"{nm[1]}由{'坏转好' if bad else '好转坏'}"})
    if reg:
        tr.append({"t": f"LOGBIAS 高于 5 的主题达到 {MAIN_N} 个（现 {len(reg['main'])} 个）" if reg["trend"] != "yes" else f"LOGBIAS 高于 5 的主题少于 {MAIN_N} 个（现 {len(reg['main'])} 个）", "e": "产业趋势成立，转向主线行业" if reg["trend"] != "yes" else "产业趋势消失，风格改由美债与资金决定"})
        if reg["rate"] != "down":
            tr.append({"t": f"美债 10Y 跌破 {reg['us0'] - US_THR:.2f}%（现 {reg['us']:.2f}%）", "e": "美债转为下行，有利于成长"})
        if reg["rate"] != "up":
            tr.append({"t": f"美债 10Y 升破 {reg['us0'] + US_THR:.2f}%（现 {reg['us']:.2f}%）", "e": "美债转为上行，有利于价值"})
    miss = [r[0] for r in stg["rules"][nx] if r[1] is False]
    if miss:
        tr.append({"t": "；".join(miss[:3]), "e": f"满足后进入第 {nx} 段（{stg['info'][nx][0]}）"})
    h = stg["hist"]
    j = max(0, len(stg["dates"]) - 5)
    pst = max(STAGES, key=lambda s: (h[s][j] if h[s][j] is not None else -1))
    chg = [{"k": "估值分", "a": pos["prev"], "b": pos["score"]}, {"k": "三因素好的个数", "a": dr["prev"], "b": dr["good"]}, {"k": "八段（引擎）", "a": pst, "b": stg["engine"][0]}]
    log(f"[体系] {head}；估值对应 {lo}–{hi}%，执行 {run}{'，极度防御' if guard else ''}；第 {st} 段；风格 {reg['style'] if reg else '-'}；分歧 {len(con)} 条")
    return {"head": head, "run": run, "guard": guard, "floor": f, "edge": edge, "act": act, "conflicts": con, "triggers": tr, "changes": chg, "next": nx, "combo": combo, "position": pos, "direction": dr}


def build_monitor(pos, dr, stg, reg, X, pend, raw, mt, close, gv, sectors, fund_n) -> list:
    """总结论的一页监控表：每个指标的定位、当前值、近一月变化、走势、状态、判断标准。"""
    def row(name, role, v, light, word, rule, chart, s, chg=None, nd=1, unit="", monthly=False, date=None):
        s = s.dropna()
        k = 1 if monthly else 20
        d = float(s.iloc[-1] - s.iloc[-1 - k]) if chg is None and len(s) > k else None
        sp = s.iloc[-24:] if monthly else s.iloc[-242:][::-5][::-1]
        return {"name": name, "role": role, "v": v, "l": light, "w": word, "rule": rule, "chart": chart, "chg": chg if chg is not None else (f"{d:+.{nd}f}{unit}" if d is not None else "-"),
                "sp": [jnum(x, 3) for x in sp], "date": date or jdate(s.index[-1])}
    it = {x["k"]: x for x in pos["items"]}
    pl = lambda k: 1 if (it[k]["s"] or 50) >= 60 else -1 if (it[k]["s"] or 50) < 40 else 0
    L = lambda s: float(s.dropna().iloc[-1])
    p = pend.iloc[-1]
    a = [row("A股 ERP", "主指标 50%", f"{p['erp']:.2f}%（z {p['z']:+.2f}）", pl("erp"), it["erp"]["word"], "z ≥ 1.5 很便宜；≤ −1.5 很贵", "n0", pend["z"], nd=2, unit=" z"),
         row("五年之锚偏离度", "辅助 20%", it["anchor"]["v"], pl("anchor"), it["anchor"]["word"], "≤ −10% 便宜；≥ 20% 很贵", "m1", X["anchor"], unit="pct"),
         row("偏股基金三年年化", "辅助 20%", it["fund"]["v"], pl("fund"), it["fund"]["word"], "≤ 0% 便宜；≥ 20% 很贵", "m4", X["fund"], unit="pct"),
         row("周线 RSI", "辅助 10%", it["rsi"]["v"], pl("rsi"), "偏冷" if pl("rsi") > 0 else "偏热" if pl("rsi") < 0 else "中性", "≤ 35 偏冷；≥ 65 偏热", "m3", X["rsi"])]
    m1, bci = mt["m1"].dropna().rolling(3, min_periods=1).mean(), mt["bci"].dropna().rolling(3, min_periods=2).mean()
    sg = lambda x: "升" if x > 0 else "降"
    V = {q["k"]: q["v"] for q in dr["parts"]}
    good = lambda v: "利好" if v > 0 else "不利" if v < 0 else "不明"
    dm, ds = float(m1.iloc[-1] - m1.iloc[-7]), float(mt["sf"].dropna().iloc[-1] - mt["sf"].dropna().iloc[-7])
    pt = dr["ppi"]
    b = [row("风险溢价的摆动", "① 风险溢价", ("正向便宜一侧" if p["state"] < 0 else "正向昂贵一侧") + "摆动", V["erp"], good(V["erp"]), "触及 z 1.6 后回头为好", "n0", pend["z"], nd=2, unit=" z"),
         row("M1 同比", "② 流动性", f"{L(mt['m1']):.1f}%（半年{dm:+.1f}）", int(np.sign(dm)), "回升" if dm > 0 else "回落", "3 月均值高于半年前为好", "k4", mt["m1"], unit="pct", monthly=True),
         row("社融存量同比", "② 流动性", f"{L(mt['sf']):.1f}%（半年{ds:+.1f}）", int(np.sign(ds)), "回升" if ds > 0 else "回落", "增速高于半年前为好", "k4", mt["sf"], unit="pct", monthly=True),
         row("BCI 利润前瞻", "③ 盈利（判定）", f"{L(mt['bci']):.1f}（均值半年{float(bci.iloc[-1] - bci.iloc[-7]):+.1f}）", V["prof"], good(V["prof"]), "3 月均值高于半年前为好", "k10", mt["bci"], monthly=True),
         row("PPI 同比的趋势", "③ 盈利（前瞻）", f"{L(mt['ppi']):.1f}%", pt["v"], pt["word"], "见顶回落 = 利润将走弱", "k10", mt["ppi"], unit="pct", monthly=True)]
    ma60 = close.rolling(60).mean()
    mg = raw["d"]["沪深两市:融资融券余额"].dropna()
    m60 = (mg / mg.shift(60) - 1) * 100
    ar = (mt["acct"].rolling(3).mean() / mt["acct"].rolling(12).mean())
    f3 = mt["fund"].dropna().rolling(3).sum()
    fp = _pct_rank(f3, 36, 24)
    c0, m0 = float(close.iloc[-1]), float(ma60.iloc[-1])
    x, y, z, e = L(m60), L(ar), L(fp), L(mt["eff3"])
    c = [row("万得全A 与 60 日线", "趋势位置", f"{c0:.0f} / {m0:.0f}", 1 if c0 > m0 else -1, "在上方" if c0 > m0 else "在下方", "站上且均线上行 → 第 III 段", "k1", close, chg=f"{(c0 / float(close.iloc[-21]) - 1) * 100:+.1f}%"),
         row("两融余额（60 日变动）", "杠杆资金", f"{x:+.1f}%", 1 if x >= 3 else -1 if x <= -5 else 0, "流入" if x >= 3 else "加速流出" if x <= -5 else "平稳", "≥ 3% 入场；≤ −5% 流出", "k6", m60, unit="pct"),
         row("沪市新增开户", "散户入场", f"年均的 {y:.2f} 倍", 1 if y >= 1.05 else -1 if y < .95 else 0, "升温" if y >= 1.05 else "冷清" if y < .95 else "平稳", "≥ 1.05 升温；< 0.95 冷清", "k7", ar, nd=2, monthly=True),
         row("新发偏股基金", "公募弹药", f"3 年 {z:.0f} 分位", -1 if z >= 85 else 0, "过热" if z >= 85 else "偏低" if z <= 40 else "中等", "≥ 85 分位 = 入场高潮（IV）", "k6", fp, nd=0, monthly=True),
         row("推动效率（3 个月）", "资金疲劳", f"{e:+.2f}", int(np.sign(e)) if abs(e) > .02 else 0, "推得动" if e > .02 else "推不动" if e < -.02 else "很弱", "涨跌幅 ÷ 换手率，越高越有力", "k9", mt["eff3"], nd=2, monthly=True)]
    g = [{"k": "pos", "rows": a}, {"k": "dir", "rows": b}, {"k": "stage", "rows": c}]
    if reg:
        sm = next((q for q in sectors if "半导体" in q["name"]), None)
        sd = pd.Series(sm["dev"], index=pd.to_datetime(sm["dates"]), dtype=float).dropna() * 100
        us = raw["d"]["美国:国债收益率:10年"].dropna()
        o = (fund_n or {}).get("g1") or {}
        sp = pd.Series(o.get("spread", []), index=pd.to_datetime(o.get("dates", [])), dtype=float).dropna()
        rt = {"down": 1, "up": -1, "flat": 0}[reg["rate"]]
        n, pc = len(reg["main"]), reg["odds"]
        r1 = {
            "name": "行业偏离度主线数", "role": "判定一·公募定价", "v": f"{n} 个主题 > 5", "l": 1 if reg["trend"] == "yes" and reg["lead"] == "科技成长" else -1 if reg["trend"] == "no" else 0, "w": "成立" if reg["trend"] == "yes" else "萌芽" if reg["trend"] == "bud" else "没有趋势",
            "rule": f"≥ {MAIN_N} 个 = 产业趋势成立", "chart": "m5", "chg": "-", "sp": [], "date": reg["log_date"]}
        g.append({"k": "style", "rows": [r1,
            row("科创半导体偏离度", "判定一·佐证", f"{reg['semi']['now']:+.1f}%", 1 if reg["semi"]["up"] else -1, "站稳均线" if reg["semi"]["up"] else "跌破均线", "当日与 20 日均都 > 0", "s1", sd, unit="pct"),
            row("美债 10Y", "判定二·外资定价", f"{reg['us']:.2f}%（半年{reg['dus']:+.2f}）", rt, {1: "利成长", -1: "利价值", 0: "不给方向"}[rt], f"半年降 {US_THR} 利成长；升则利价值", "f2", us, nd=2, unit="pct"),
            row("成长/价值比价", "确认", f"{reg['gv_now']:.2f} / 年线 {reg['gv_ma_now']:.2f}", 1 if reg["gvup"] else -1, "成长占优" if reg["gvup"] else "价值占优", "在 242 日线上方 = 成长", "n1", gv, nd=2),
            row("成长−价值 40 日差", "赔率", f"{pc:.0f} 分位" if pc is not None else "-", 0 if pc is None or 10 < pc < 90 else 1 if pc <= 10 else -1, "中性" if pc is None or 10 < pc < 90 else "成长超跌" if pc <= 10 else "成长过热", "≤ 10 成长超跌；≥ 90 成长过热", "so1", sp, unit="pct")]})
    return g


def load_defense(wb) -> dict:
    """极度防御名单与历史表现。名单在「参数设置」修改；历史表现为 iFinD 区间涨跌幅（前复权），不随 Excel 刷新。"""
    a, h = AUX.get("defense"), AUX.get("defense_hist")
    if a is None or a.empty:
        return None
    t = lambda v: "" if v is None or v != v else str(v).strip()
    num = lambda v: v if isinstance(v, (int, float)) else None
    own = {}
    rows = _rows(wb, "资金属性-个股")
    if rows:
        hd = [_cell_str(x) for x in rows[1]]
        g = lambda x, n: x[hd.index(n)] if n in hd and hd.index(n) < len(x) else None
        own = {_cell_str(x[0]): [_cell_str(g(x, "主导资金")), _cell_str(g(x, "边际资金")) + _cell_str(g(x, "边际方向")), jnum(g(x, "市值(亿)"), 0)] for x in rows[2:] if x[0]}
    L = [{"code": t(x["代码"]), "name": t(x["名称"]), "kind": t(x["类别"]), "note": t(x["备注"]), "dy": jnum(num(x["股息率%"])), "pb": jnum(num(x["市净率"])), "own": own.get(t(x["代码"]))} for _, x in a.iterrows()]
    H = []
    if h is not None:
        for _, x in h.iterrows():
            v = pd.to_numeric(x.iloc[3:], errors="coerce").dropna()
            H.append({"a": jdate(pd.Timestamp(x["起始"])), "b": jdate(pd.Timestamp(x["截止"])), "m": jnum(x.iloc[2], 1), "v": jnum(v.mean(), 1), "n": len(v), "worst": f"{v.idxmin()} {v.min():+.1f}%", "up": int((v > 0).sum())})
    return {"list": L, "hist": H, "date": jdate(pd.Timestamp(a["估值日期"].iloc[0])) if t(a["估值日期"].iloc[0]) else ""}


def add_journal(payload, previous) -> None:
    """判断记录：每个数据日一行（同日覆盖），随 data.js 和看板 HTML 一起保存。用于以后检验当时的判断，不参与计算。"""
    keep = {x["数据日"]: x for x in previous}
    s, r, st = payload.get("system"), payload.get("regime"), (payload.get("chips") or {}).get("stage")
    if s and st:
        row = {"数据日": payload["summary"]["asof"], "估值分": s["position"]["score"], "参考仓位": f"{s['position']['lo']}-{s['position']['hi']}%", "执行仓位": s["run"], "极度防御": "是" if s["guard"] else "否", "三因素好": s["direction"]["good"], "三因素坏": s["direction"]["bad"], "方向": s["direction"]["verdict"],
               "八段": st["final"], "八段来源": "人工" if st["manual"] else "引擎", "风格": r["style"] if r else "", "定价权": r["pricer"] if r else "", "趋势主题数": len(r["main"]) if r else "", "半导体偏离": r["semi"]["now"] if r else "", "美债120日变动": r["dus"] if r else "",
               "万得全A": payload["anchor"]["close"][-1]}
        keep[row["数据日"]] = row
    payload["journal"] = [keep[k] for k in sorted(keep)]
    log(f"[记录] 判断记录 {len(keep)} 条")


def build_chips(wb, df, wk, macro, ind, fund, sectors, odds) -> dict:
    """总入口：返回 {chips, overseas, regime}；缺表或计算失败时返回 {}，原有看板照常生成。"""
    try:
        load_aux(wb)
        raw = load_chips(wb)
        if raw is None:
            return {}
        close = df.set_index("date")["close"]
        ix = pd.DatetimeIndex(df["date"])
        labels = load_stage_labels(wb)
        pend = calc_erp_pendulum(macro)
        mt = _month_table(raw, close)
        nature = load_fund_nature(wb)
        nd = nature.pop("_diff") if nature else None
        if nature:                                             # 行业总市值（全行业口径，iFinD），用于行业资金属性表排序
            cap = AUX.get("sector")
            if cap is not None:
                for _, q in cap.iterrows():
                    k = _cell_str(q["行业"])
                    if k in nature["industry"] and isinstance(q.iloc[2], (int, float)):
                        nature["industry"][k]["mc"] = jnum(q.iloc[2], 0)
                nature["cap_date"] = jdate(pd.Timestamp(cap.iloc[0, 3])) if _cell_str(cap.iloc[0, 3]) else ""
                miss = [k for k, x in nature["industry"].items() if x.get("mc") is None]
                if miss:
                    log(f"[行业资金] 缺总市值，排在最后：{'、'.join(miss)}")
        if nature and raw["pe"] is not None:                   # 行业市盈率：最新季均与 2014 年以来分位
            for k, x in nature["industry"].items():
                z = raw["pe"][k].dropna() if k in raw["pe"] else []
                if len(z) >= 12:
                    x["pe"] = [jnum(z.iloc[-1], 1), jnum((z <= z.iloc[-1]).mean() * 100, 0)]
        ovs = calc_overseas_chain(raw, mt, ix)
        fac = calc_three_factors(mt, pend, labels["factors"])
        stg = calc_stage_scores(df, wk, raw, mt, pend, nd, labels, nature)
        gv = _ratio_gv(wb)
        reg = None
        if raw["sector"] is not None:
            sec, b_, g_ = raw["sector"], close, gv
            if sec.index[-1] > ix[-1]:
                sec.index = list(sec.index[:-1]) + [ix[-1]]
                for q in raw["status"]:
                    if "指数点位" in q["key"]:
                        q["last"] = jdate(ix[-1])
            if raw["sec_mean"]:                                # 行业是月均值，基准与成长/价值也用同月均值，口径一致才能相减
                mean = lambda z: pd.Series(z.groupby(z.index + pd.offsets.MonthEnd(0)).mean())
                fix = lambda z: z.set_axis([t if t <= ix[-1] else ix[-1] for t in z.index])
                b_, g_ = fix(mean(close)), fix(mean(gv))
            reg = calc_style_system(raw, ovs, nature, ind, sectors, odds, mt, gv, calc_mainline((sec, raw["grp"]), b_, g_, mt), labels)
            dv = reg.pop("_div")
            ra = (dv / close.reindex(dv.index)).dropna()
            ra = ra / ra.iloc[0]
            reg["sec_mean"] = raw["sec_mean"]
            reg.update(div_dates=[jdate(x) for x in ra.index], div_ra=_lst(ra, 3), cn10=_lst(raw["cn10"].reindex(ra.index).ffill()))
        d = raw["d"]
        dax = ix
        al = lambda s: s.dropna().reindex(s.dropna().index.union(ix)).ffill(limit=8)
        p = pend.iloc[-1]
        hi12 = mt["close"] >= mt["close"].rolling(12).max() * .995
        dv_ = hi12 & (mt["amt"] < mt["amt"].rolling(12).max() * .8)
        z = pend["z"]
        chips = {
            "asof": jdate(ix[-1]),
            "monthly": {"dates": [jdate(x) for x in mt.index], **{k: _lst(mt[k], n) for k, n in (("close", 0), ("m1", 1), ("m2", 1), ("sc", 1), ("sf", 1), ("res", 2), ("exc", 2),
                        ("acct", 1), ("depr", 3), ("ipo", 0), ("ins", 1), ("turn", 1), ("ret", 1), ("eff3", 3), ("bci", 1), ("ppi", 1), ("fund", 0))},
                        "diverge": [int(x) for x in dv_.fillna(False)]},
            "daily": {"dates": [jdate(x) for x in dax], "margin": _lst(al(d["沪深两市:融资融券余额"]).reindex(dax), 0),
                      "dr007": _lst(al(d["DR007"]).rolling(20).mean().reindex(dax)), "cn10": _lst(al(raw["cn10"]).reindex(dax))},
            "erp": {"dates": [jdate(x) for x in pend.index], "erp": _lst(pend["erp"]), "mean": _lst(pend["mean"]), **{k: _lst(pend["mean"] + s * pend["sd"]) for k, s in (("u1", 1), ("d1", -1), ("u2", 2), ("d2", -2))},
                    "z": jnum(z.iloc[-1]), "state": int(p["state"]), "pole": jdate(p["pole"]) if p["pole"] is not None else None, "pole_z": jnum(z.get(p["pole"])) if p["pole"] is not None else None},
            "factors": fac, "stage": stg, "labels": labels["stages"], "nature": nature,
            "depts": calc_dept_table(raw, mt, nature, ovs),
            "status": raw["status"],
        }
        pos, dr = calc_position(df, wk, fund, pend), calc_direction(fac, mt, pend, close)
        X = pos.pop("_X")
        system = calc_system(pos, dr, stg, reg, pend, close)
        system["defense"] = load_defense(wb)
        system["monitor"] = build_monitor(pos, dr, stg, reg, X, pend, raw, mt, close, gv, sectors, odds)
        out = {"chips": chips, "overseas": ovs, "system": system}
        if reg:
            out["regime"] = reg
        return out
    except Exception as e:                                     # 新模块出错不拖垮原看板，但要在日志里说清楚
        import traceback
        log(f"[筹码] 计算失败，本次看板不含新模块：{type(e).__name__}: {e}")
        for ln in traceback.format_exc().strip().splitlines()[-4:]:
            log("    " + ln)
        return {}


# ---------------------------------------------------------------- 主流程
def build(wb, source_name: str = "database01.xlsx") -> dict:
    t0 = time.perf_counter()
    log(f"读取 {source_name}")
    sheet_cache: dict = {}
    try:
        df = load_allashare(wb)
        log(f"万得全A: {len(df)} 行, {jdate(df['date'].iloc[0])} ~ {jdate(df['date'].iloc[-1])}")

        df["ma1250"] = df["close"].rolling(window=1250, min_periods=1).mean()
        df["upper"] = df["ma1250"] * 1.2
        df["lower"] = df["ma1250"] * 0.8
        df["rsi"] = calculate_rsi(df["close"], period=14)

        wk = resample_to_weekly(df[["date", "close"]])
        wk["rsi"] = calculate_rsi(wk["close"], period=14)
        log(f"周线: {len(wk)} 周, 末日 {jdate(wk.index[-1])}")

        fund = load_fund(wb)
        log(f"万得偏股型基金指数: {len(fund)} 行, {jdate(fund['date'].iloc[0])} ~ {jdate(fund['date'].iloc[-1])}")
        fund["rolling3y"] = ((fund["close"] / fund["close"].shift(750)) ** (1 / 3) - 1) * 100

        ind = load_industry(wb)
        log(f"行业表: {len(ind['codes'])} 行业 x {len(ind['dates'])} 日期: {ind['dates'][0]} ~ {ind['dates'][-1]}")

        sectors = load_sectors(wb)
        log(f"板块表: {len(sectors)} 张（均线偏离度）")

        macro = load_macro(wb, sheet_cache=sheet_cache)
        log(f"宏观 EDB 表: {len(macro)} 张")

        dividend = load_dividend(wb)
        log(f"红利资产择时: {len(dividend['dates'])} 行")

        liquor = load_liquor(wb)
        log(f"白酒行业看板: 表1 {len(liquor['forecast'])} 家 | PE {len(liquor['pe']['pe'])} 点 | "
            f"茅台批价 {len(liquor['maotai']['dates'])} 日 | 刻舟 {len(liquor['boat']['left_dates'])} 交易日")

        hog = load_hog(wb)

        odds = load_style_odds(wb, sheet_cache=sheet_cache)

        chips = build_chips(wb, df, wk, macro, ind, fund, sectors, odds)
    finally:
        wb.close()
        sheet_cache.clear()
    log(f"xlsx 单次读取+指标计算耗时: {time.perf_counter() - t0:.2f}s")

    last = df.iloc[-1]
    lastw = wk.iloc[-1]
    lastf = fund.iloc[-1]
    log("---- 末端自校 ----")
    log(f"全A 收盘 {last['close']:.2f} | MA1250 {last['ma1250']:.2f} | 偏离 {(last['close']/last['ma1250']-1)*100:+.2f}% | 距上轨 {(last['upper']/last['close']-1)*100:+.2f}%")
    log(f"日RSI {last['rsi']:.2f} | 周RSI {lastw['rsi']:.2f} | 基金 {lastf['close']:.2f} | 滚动年化 {lastf['rolling3y']:+.2f}%")

    latest_i = -1  # 行业表最新一列（列头即日期，倒序或正序不确定，取 dates 中最大值列）
    di = int(np.argmax(pd.to_datetime(ind["dates"])))
    latest_col = [row[di] for row in ind["values"]]
    over = sum(1 for v in latest_col if v is not None and v >= 15)
    main = sum(1 for v in latest_col if v is not None and 5 < v < 15)
    stop = sum(1 for v in latest_col if v is not None and v <= -5)
    log(f"LOGBIAS 最新列 {ind['dates'][di]}: 过热≥15 {over} | 主线5~15 {main} | 止损≤-5 {stop}")
    # 前一有效日期列计数（摘要 Δ 徽章与广度变化用）
    _ds = sorted(range(len(ind["dates"])), key=lambda i: ind["dates"][i])
    dpi = _ds[-2] if len(_ds) > 1 else -1
    if dpi >= 0:
        prev_col = [row[dpi] for row in ind["values"]]
        prev_over = sum(1 for v in prev_col if v is not None and v >= 15)
        prev_stop = sum(1 for v in prev_col if v is not None and v <= -5)
    else:
        prev_over, prev_stop = None, None
    total_ind = len(ind["names"])
    log(f"LOGBIAS 前一列 {ind['dates'][dpi] if dpi >= 0 else '-'}: 过热 {prev_over} | 止损 {prev_stop} · 广度止损占比 {stop}/{total_ind}={round(stop/total_ind*100,1)}%")

    return {
        "_meta": {
            "stamp": datetime.now().strftime("%Y%m%d%H%M%S"),
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": source_name,
            "version": "phase1",
        },
        "anchor": {
            "dates": [jdate(d) for d in df["date"]],
            "close": [jnum(v) for v in df["close"]],
            "ma1250": [jnum(v) for v in df["ma1250"]],
            "upper": [jnum(v) for v in df["upper"]],
            "lower": [jnum(v) for v in df["lower"]],
        },
        "rsi_d": {
            "dates": [jdate(d) for d in df["date"]],
            "rsi": [jnum(v) for v in df["rsi"]],
        },
        "rsi_w": {
            "dates": [jdate(d) for d in wk.index],
            "rsi": [jnum(v) for v in wk["rsi"]],
        },
        "fund": {
            "dates": [jdate(d) for d in fund["date"]],
            "close": [jnum(v) for v in fund["close"]],
            "rolling3y": [jnum(v) for v in fund["rolling3y"]],
        },
        "summary": {
            "asof": jdate(df["date"].iloc[-1]),
            "n_rows_all": int(len(df)),
            "n_rows_fund": int(len(fund)),
            "industry_dates": ind["dates"],
            "latest_industry_date": ind["dates"][di],
            "logbias_counts": {"overheated": over, "mainline": main, "stoploss": stop,
                                "total": total_ind,
                                "stoploss_pct": round(stop / total_ind * 100, 1) if total_ind else None},
            "logbias_prev": {"overheated": prev_over, "stoploss": prev_stop, "date": ind["dates"][dpi] if dpi >= 0 else None},
            "logbias_top": ind["names"][int(np.nanargmax(np.array([v if v is not None else np.nan for v in latest_col], dtype=float)))],
            "logbias_bottom": ind["names"][int(np.nanargmin(np.array([v if v is not None else np.nan for v in latest_col], dtype=float)))],
        },
        "logbias": ind,
        "sectors": sectors,
        "macro": macro,
        "dividend": dividend,
        "liquor": liquor,
        "hog": hog,
        "style_odds": odds,
        **chips,
    }
