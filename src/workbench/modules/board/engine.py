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


def load_chips(wb) -> dict:
    """读月度、日度两张筹码表与人工标注，返回原始数据（DataFrame），供后续函数共用。"""
    m, d = _rows(wb, "筹码-月度"), _rows(wb, "筹码-日度")
    if m is None or d is None:
        return None
    raw = {"m": _edb_frame(m), "d": _edb_frame(d)}
    # 月度指标有的记在月末、有的记在当月最后交易日，统一归到自然月末，否则对齐时会丢数
    n0 = raw["m"].notna().sum()
    raw["m"] = raw["m"].groupby(raw["m"].index + pd.offsets.MonthEnd(0)).last()
    lost = n0 - raw["m"].notna().sum()
    if lost.any():
        log(f"[筹码] 注意：同一指标同月有多行，只取最后一个：{lost[lost > 0].to_dict()}")
    div = [r for r in wb["红利资产择时"].iter_rows(min_col=2, max_col=4, values_only=True)
           if hasattr(r[0], "year") and isinstance(r[1], (int, float)) and isinstance(r[2], (int, float)) and r[2]]
    x = pd.DataFrame(div, columns=["d", "idx", "y"]).set_index("d").sort_index()
    x = x[~x.index.duplicated()]
    raw["div_idx"] = x["idx"].astype(float)
    y = x["y"].astype(float)                                  # 2015 起沿用原表
    old = raw["d"]["中债国债到期收益率:10年"].dropna()
    raw["cn10"] = pd.concat([old[old.index < y.index[0]], y, old[old.index > y.index[-1]]]).sort_index()
    log(f"[筹码] 月度 {raw['m'].shape[0]} 行 x {raw['m'].shape[1]} 指标；日度 {raw['d'].shape[0]} 行 x {raw['d'].shape[1]} 指标；末月 {jdate(raw['m'].index[-1])}")
    return raw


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
    f["cap"] = g("沪市:股票:市价总值") + g("深交所:上市公司市价总值:期末值") / 100      # 百万元 → 亿元
    f["depr"] = f["dep"] / f["cap"]
    f["ipo"], f["ins"] = g("首发金额:A股"), g("高管增减持:净增减持金额") / 1e4             # 万元 → 亿元
    f["amt"] = g("股票总成交金额:当月值")
    f["turn"] = f["amt"] / f["cap"] * 100
    f["ret"] = f["close"].pct_change() * 100
    f["eff"] = f["ret"] / f["turn"]
    f["eff3"] = f["ret"].rolling(3).sum() / f["turn"].rolling(3).sum()
    f["bci"], f["ppi"] = g("BCI:企业利润前瞻指数"), g("PPI:当月同比")
    f["st"], f["gd"] = g("银行结售汇:以美元计价:差额:银行代客"), g("银行代客涉外收付款:以美元计价:收支差额:经常项目:货物贸易")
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
    ERP：之摆方向；流动性：M1、社融同比较 6 个月前的方向（社融不跨 2017-01 口径断点）；盈利：PPI 同比、BCI 利润前瞻的 6 个月方向。"""
    e = pend["state"].resample("ME").last().reindex(mt.index)
    m1 = mt["m1"].rolling(3, min_periods=1).mean()
    sf = mt["sf"].copy()
    d_sf = sf.diff(6)
    d_sf[(sf.index >= "2017-01-01") & (sf.index < "2017-07-01")] = np.nan
    comb = lambda *a: np.sign(pd.concat([np.sign(x) for x in a], axis=1).mean(axis=1))
    liq = comb(m1.diff(6), d_sf)
    liq = liq.where(liq != 0, np.sign(m1.diff(3)))
    bci = mt["bci"].rolling(3, min_periods=2).mean()
    prof = comb(mt["ppi"].diff(6), bci.diff(6))
    prof = prof.where(prof != 0, np.sign(mt["ppi"].diff(3)))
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


def calc_stage_scores(df, wk, raw, mt, pend, nature, labels) -> dict:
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
            "now": {k: jnum(S[k].iloc[-1], 0) for k in STAGES}, "rules": {k: [[t, v] for t, v in det[k]] for k in STAGES},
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
    dl = lambda p: pd.Timestamp(p.year + 1, 4, 30) if p.month == 12 else {3: pd.Timestamp(p.year, 4, 30), 6: pd.Timestamp(p.year, 8, 31), 9: pd.Timestamp(p.year, 10, 31)}[p.month]
    out["_diff"] = {c: pd.Series(pick(c, "diff").values, index=[dl(pd.Timestamp(p)) for p in per]).dropna().groupby(level=0).last() for c in cats}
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
        add("海外", "净结汇率（6个月）", mt["settle"], "%", 1, 1, 2, note="自算口径，只看方向")
        add("海外", "外汇占款（3个月增减）", mt["fxr"].rolling(3).sum(), "亿元", 1, 0, 50)
        rows[-1]["flow"] = int(np.sign(rows[-1]["v"])) if abs(rows[-1]["v"]) > 50 else 0
    add("海外", "QFII/RQFII 净流入", raw["m"]["QFII及RQFII渠道净流入"], "亿美元", 1, 0, 0, freq="H", note="半年度为主，有缺期")
    rows[-1]["flow"] = int(np.sign(rows[-1]["v"]))
    if nature:
        v = nature["cats"]["外资"]; x = v["diff"][-1]
        rows.append({"dept": "海外", "name": "外资净增持扩散度", "v": x, "unit": "%", "date": nature["periods"][-1], "pct": None,
                     "chg": jnum(x - v["diff"][-2], 2), "flow": int(np.sign(x)) if abs(x) >= 1 else 0, "note": "前十大股东口径，季度"})
    hk = raw["d"]["港股通:累计净买入额(人民币)"].dropna().resample("QE").last().diff() / 100
    if len(hk.dropna()) > 2:
        x = float(hk.iloc[-1])
        rows.append({"dept": "海外", "name": "港股通南向净买入（本季）", "v": jnum(x, 0), "unit": "亿元", "date": jdate(raw["d"]["港股通:累计净买入额(人民币)"].last_valid_index()),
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

    def node(name, s, unit, nd, up_good, thr, freq="D", desc="", level=None):
        s = s.dropna(); k = 60 if freq == "D" else 3
        x, dv = float(s.iloc[-1]), float(s.iloc[-1] - s.iloc[-1 - k])
        g = (int(np.sign(dv)) if abs(dv) > thr else 0) * (1 if up_good else -1)
        if level is not None:
            g = level(x, dv)
        return {"name": name, "v": jnum(x, nd), "unit": unit, "chg": jnum(dv, nd), "date": jdate(s.index[-1]), "wind": g, "desc": desc}

    nodes = [node("美元指数", dxy, "", 1, False, 1, desc="走强压制成长"),
             node("美债10Y", us, "%", 2, False, .1, desc="成长的贴现率锚"),
             node("中美利差", sp, "%", 2, False, .1, desc="越高越倾向持有美元"),
             node("人民币近12月升值", app, "%", 1, True, .5, desc="升值预期推动结汇"),
             node("持汇综合收益", carry, "%", 2, False, .2, desc="＞0 倾向持汇，＜0 加快结汇", level=lambda x, dv: -int(np.sign(x)) if abs(x) > .3 else 0),
             node("6个月净结汇率", mt["settle"], "%", 1, True, 2, "M", "企业结汇快慢（自算口径）"),
             node("外汇占款3月增减", mt["fxr"].rolling(3).sum(), "亿元", 0, True, 0, "M", "可跨境资金的水位", level=lambda x, dv: int(np.sign(x)) if abs(x) > 50 else 0),
             node("纳斯达克", nq, "点", 0, True, 500, desc="全球风险偏好")]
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
    return {"dates": [jdate(x) for x in ax], "spread": _lst(sp), "fx": _lst(fx, 4), "app": _lst(app), "carry": _lst(carry), "us10": _lst(us), "dxy": _lst(dxy, 1),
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


def calc_mainline(rows, close, gv, mt) -> dict:
    """季度主线：近两季超额收益前 5 的行业中，≥3 个同属一类、且与上季前 5 重合 ≥2 个，才算有明确主线。"""
    hdr = rows[1]
    n = max(i for i, x in enumerate(hdr) if hasattr(x, "year")) + 1
    Q = [pd.Timestamp(x) for x in hdr[3:n]]
    P = pd.DataFrame({r[1]: pd.to_numeric(pd.Series(r[3:n]), errors="coerce").values for r in rows[2:] if r[1]}, index=Q)
    grp = {r[1]: _cell_str(r[2]) for r in rows[2:] if r[1]}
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


def calc_style_regime(ml, gv, raw, ovs, nature, ind, labels, stage) -> dict:
    """判定链：有主线→按主线；无主线且 PPI 回升→顺周期；否则红利/质量。再给贴现率、边际资金、拥挤度修正与分歧提示。"""
    q = ml["quarters"][-1]
    ma = gv.rolling(242).mean()
    gvup = bool(gv.iloc[-1] > ma.iloc[-1])
    us, cn = ovs["us10"], raw["cn10"]
    f = [v for v in us if v is not None]; dus = f[-1] - f[-61]
    dx = [v for v in ovs["dxy"] if v is not None]; ddx = dx[-1] - dx[-61]
    dcn = float(cn.iloc[-1] - cn.iloc[-61])
    di = int(np.argmax(pd.to_datetime(ind["dates"])))
    dl = [n for n, r in zip(ind["names"], ind["values"]) if r[di] is not None and 5 < r[di] < 15]
    top = "、".join(x[0] for x in q["top"])
    steps = [{"t": "有明确产业主线？", "ok": bool(q["line"]), "ev": f"近两季超额前五：{top}。最多同属「{q['major'][0]}」{q['major'][1]} 个（需 ≥3），与上季重合 {q['overlap']} 个（需 ≥2）"},
             {"t": "主线属科技成长？", "ok": q["line"] == "科技成长" if q["line"] else None, "ev": q["line"] or "没有主线，此项不适用"},
             {"t": "无主线时，PPI 在回升？", "ok": q["ppi_up"] if not q["line"] else None, "ev": f"PPI 同比 3 个月均值 {q['ppi']}%，较 6 个月前{'回升' if q['ppi_up'] else '回落'}"}]
    fixes = [{"t": "成长的贴现率", "w": -1 if dus > .1 or ddx > 1 else 1 if dus < -.1 and ddx < 1 else 0, "ev": f"60 日：美债10Y {dus:+.2f}pct，美元指数 {ddx:+.1f}"},
             {"t": "红利的贴现率", "w": 1 if dcn < -.05 else -1 if dcn > .05 else 0, "ev": f"60 日：中国10Y {dcn:+.2f}pct"},
             {"t": "边际资金（结汇）", "w": next(n["wind"] for n in ovs["nodes"] if n["name"] == "6个月净结汇率"), "ev": f"持汇综合收益 {[v for v in ovs['carry'] if v is not None][-1]:+.2f}%，确认信号 {ovs['n_sig']}/4"}]
    crowd = None
    if nature:
        c = nature["crowd"]["公募"]["科技成长"]["share"]
        crowd = float(c[-1]); rk = float(np.mean([x <= c[-1] for x in c]) * 100)
        fixes.append({"t": "机构拥挤度（科技成长）", "w": -1 if rk >= 80 else 0, "ev": f"公募重仓家数 {crowd:.1f}% 在科技成长，2021Q4 以来 {rk:.0f} 分位"})
    style = q["style"]
    warn = []
    ncyc = sum(x[1] == "周期资源" for x in q["top"])
    if style == "顺周期" and ncyc < 3:
        warn.append(f"「顺周期」只来自 PPI 回升；领涨前五行业里周期资源仅 {ncyc} 个，行情尚未确认")
    if style == "成长" and not gvup:
        warn.append("主线属科技，但国证成长/价值比值在 242 日均线之下，成长风格未获确认")
    if style != "成长" and gvup:
        warn.append("判为非成长，但国证成长/价值比值仍在 242 日均线之上")
    if stage:
        warn.append(f"八段论第 {stage['final']} 段对应的市场风格是「{STAGE_INFO[stage['final']][1]}」，与本结论并列参考")
    if not dl:
        warn.append("日度 LOGBIAS 没有行业处在主线区间（5–15），短线缺少主线")
    man = labels["style_manual"]
    log(f"[风格] {q['q']} 引擎结论 {style} | 人工结论 {man or '未填'} | 成长/价值 {gv.iloc[-1]:.3f}（MA242 {ma.iloc[-1]:.3f}）")
    ax = gv.index
    a = gv.reindex(ax)
    dv = raw["div_idx"]
    return {"style": man or style, "engine": style, "manual": man, "asof": q["q"], "steps": steps, "fixes": fixes, "warn": warn, "daily_line": dl,
            "dates": [jdate(x) for x in ax], "gv": _lst(a, 3), "gv_ma": _lst(ma, 3), "quarters": ml["quarters"], "stat": ml["stat"],
            "labels": labels["style"], "crowd": nature["crowd"] if nature else None, "crowd_p": nature["periods"] if nature else None,
            "_div": dv}


def build_chips(wb, df, wk, macro, ind) -> dict:
    """总入口：返回 {chips, overseas, regime}；缺表或计算失败时返回 {}，原有看板照常生成。"""
    try:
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
        ovs = calc_overseas_chain(raw, mt, ix)
        fac = calc_three_factors(mt, pend, labels["factors"])
        stg = calc_stage_scores(df, wk, raw, mt, pend, nd, labels)
        gv = _ratio_gv(wb)
        rows = _rows(wb, "行业指数-季度")
        reg = None
        if rows:
            reg = calc_style_regime(calc_mainline(rows, close, gv, mt), gv, raw, ovs, nature, ind, labels, stg)
            dv = reg.pop("_div")
            ra = (dv / close.reindex(dv.index)).dropna()
            ra = ra / ra.iloc[0]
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
        }
        return {"chips": chips, "overseas": ovs, "regime": reg} if reg else {"chips": chips, "overseas": ovs}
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

        chips = build_chips(wb, df, wk, macro, ind)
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
