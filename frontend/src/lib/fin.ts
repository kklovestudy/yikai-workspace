// 财务筛选的纯函数：数字格式、名单过滤与排序、CSV 导出。页面和单元测试共用。
import type { Cell, Row } from "../api/fin";

export type Fmt = "text" | "yi" | "x" | "x1" | "pct" | "spct" | "int" | "flag" | "date" | "pp";

export interface Col {
  key: string;
  label: string;
  fmt: Fmt;
  /** 列头悬停说明：口径与来源 */
  tip?: string;
}

const isNum = (v: Cell): v is number => typeof v === "number" && Number.isFinite(v);

export function fmt(v: Cell, f: Fmt): string {
  if (v == null || v === "") return f === "flag" ? "" : "-";
  switch (f) {
    case "yi":
      return isNum(v) ? v.toLocaleString("zh-CN", { maximumFractionDigits: Math.abs(v) >= 100 ? 0 : 1 }) : String(v);
    case "x":
      return isNum(v) ? v.toFixed(2) : String(v);
    case "x1":
      return isNum(v) ? v.toFixed(1) : String(v);
    case "pct":
      return isNum(v) ? `${(v * 100).toFixed(1)}%` : String(v);
    case "spct":
      return isNum(v) ? `${v > 0 ? "+" : ""}${(v * 100).toFixed(1)}%` : String(v);
    case "pp":
      return isNum(v) ? `${v > 0 ? "+" : ""}${(v * 100).toFixed(2)}pct` : String(v);
    case "int":
      return isNum(v) ? String(Math.round(v)) : String(v);
    case "flag":
      return v === 1 ? "●" : "";
    case "date":
      return String(v).slice(0, 10);
    default:
      return String(v);
  }
}

/** 行内数据条占满一格对应的数值。刻度固定，不随筛选变：分位和占比满格是 100%，合理PB÷PB 满格是 2 倍。 */
const BAR_FULL: Record<string, number> = {
  PB分位: 1, ROE分位: 1, "净现金/总市值": 1, 合理比实际: 2, 完成度: 1, 去年同期完成度: 1, 主导占比: 1,
};

/** 数据条长度 0~1；没有数据条的列、空值和负数返回 null。 */
export function barWidth(key: string, v: Cell): number | null {
  const full = BAR_FULL[key];
  return full && isNum(v) && v > 0 ? Math.min(1, v / full) : null;
}

/** 涨跌色只用于同比、变化类（红涨绿跌，A 股习惯） */
export function signClass(v: Cell, f: Fmt): string {
  if (!isNum(v) || (f !== "spct" && f !== "pp")) return "";
  return v > 0 ? "up" : v < 0 ? "dn" : "";
}

export interface Filter {
  q: string;
  ind: string;
  mcap: number;
}

export function matchText(r: Row, q: string): boolean {
  if (!q) return true;
  const s = q.trim().toLowerCase();
  const code = String(r.code ?? "").toLowerCase();
  const name = String(r.name ?? "");
  const py = String(r.py ?? "");
  return code.includes(s) || name.includes(q.trim()) || (py !== "" && py.startsWith(s));
}

export function applyFilter(rows: Row[], f: Filter, mcapKey = "market_cap"): Row[] {
  return rows.filter((r) => matchText(r, f.q) && (!f.ind || r.sw_l1 === f.ind) && (!f.mcap || (isNum(r[mcapKey]) && (r[mcapKey] as number) >= f.mcap)));
}

/** 排序：dir=0 保持后端给的默认顺序（与工作台.xlsx 一致）；空值永远排最后。 */
export function sortRows(rows: Row[], key: string | null, dir: 1 | -1 | 0): Row[] {
  if (!key || dir === 0) return rows;
  return rows
    .map((r, i) => [r, i] as const)
    .sort(([a, i], [b, j]) => {
      const x = a[key], y = b[key];
      const nx = x == null || x === "", ny = y == null || y === "";
      if (nx || ny) return nx && ny ? i - j : nx ? 1 : -1;
      const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "zh");
      return c === 0 ? i - j : c * dir;
    })
    .map(([r]) => r);
}

export function industries(rows: Row[]): string[] {
  const s = new Set<string>();
  for (const r of rows) if (r.sw_l1) s.add(String(r.sw_l1));
  return [...s].sort((a, b) => a.localeCompare(b, "zh"));
}

function csvCell(v: string): string {
  return /[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v;
}

/** 导出 CSV：数字保留原值（比例为小数），代码列原样（不会丢前导零），带 BOM 让 Excel 认中文。 */
export function toCsv(rows: Row[], cols: Col[]): string {
  const head = cols.map((c) => csvCell(c.label)).join(",");
  const body = rows.map((r) => cols.map((c) => {
    const v = r[c.key];
    if (v == null) return "";
    if (c.fmt === "text" && c.key === "code") return csvCell(`${v}`);
    return csvCell(String(v));
  }).join(","));
  return "\ufeff" + [head, ...body].join("\r\n");
}

export function download(name: string, text: string, type = "text/csv;charset=utf-8") {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/** 季报跟踪的超预期判断，与后端 beat_tag 一致：差距超过往年外推误差才算；误差为空（历史不足）不判断，没有这一列按 5% */
export function beatTag(v: Cell, err: Cell | undefined = 0.05): string {
  if (!isNum(v) || !isNum(err)) return "";
  return v > 1 + err ? "超预期" : v < 1 - err ? "不及预期" : "符合预期";
}

/** 历史序列里落在所选区间的那一段。start 是后端给的区间起点日期；没有起点说明区间里一个点都没有。 */
export function windowSeries<T>(series: T[], start: string | null | undefined, day: (p: T) => string): T[] {
  return start ? series.filter((p) => day(p) >= start) : [];
}

/** 名单行的稳定编号：代码；同一代码出现多行时补序号。排序、筛选后同一行还是同一个编号，表格不用整行重建。 */
export function rowKeys(rows: { code?: unknown }[]): string[] {
  const seen = new Map<string, number>();
  return rows.map((r) => {
    const code = String(r.code);
    const n = seen.get(code) ?? 0;
    seen.set(code, n + 1);
    return n ? `${code}#${n}` : code;
  });
}
