"""看板计算引擎：原样搬自 engine.py（一期，2026-12-18 版，口径以它为准，技术设计 6.2）。

只替换了输入输出，计算部分逐字保留，方便和原文件 diff 核对：
- 去掉 py312_lib 依赖自举和 XLSX / data.js / refresh.log 路径常量：工作簿由调用方传入
  （workbench.modules.board.pipeline 先用 openpyxl 整份读出、过完契约校验再交给这里）；
- log() 改为转发给调用方设置的回调（任务日志），不再写 refresh.log、不 print；
- build(wb, source_name) 接收已打开的工作簿，不再自己 load_workbook；
- 删去 write_data_js、try_pdf、main 和 is_trading_day：产出改为数据集（pipeline 负责），
  交易日历迁到 workbench.calendar（去掉了把调休补班周末当交易日的 bug）。

各 load_* 函数里 `wb is None` 时自己打开 XLSX 的分支保留原样但不会走到（XLSX 为 None）。
"""
import hashlib
import math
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
    股债收益差 = 10Y收益率 − 股息率；均值与 σ 取扩张窗口（min 60 期，历史全样本概率分布），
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
        spread_raw.append(y - dv if (y is not None and dv is not None) else None)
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
    }
