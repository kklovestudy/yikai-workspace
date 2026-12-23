// 量化策略页签的纯函数。
import type { Row } from "../api/fin";

export type Pool = "" | "cand" | "watch" | "all"; // 空：只看入选

export function byPool(rows: Row[], pool: string): Row[] {
  if (pool === "all") return rows;
  const head = pool === "cand" ? "候补" : pool === "watch" ? "观察" : "入选";
  return rows.filter((r) => String(r.状态 ?? "").startsWith(head));
}

/** 这批股票里一个数都没有的列不显示，例如看观察名单时的权重。 */
export function filledCols<T extends { key: string }>(cols: T[], rows: Row[]): T[] {
  return rows.length ? cols.filter((c) => rows.some((r) => r[c.key] !== null && r[c.key] !== undefined && r[c.key] !== "")) : cols;
}

/** 参数值：大数加千分位，小数最多两位。 */
export function paramText(v: string | number): string {
  return typeof v === "number" ? v.toLocaleString("zh-CN", { maximumFractionDigits: 2 }) : v;
}

/** 入选股票的权重合计；一只都没有权重时返回 null，页面显示“-”。 */
export function totalWeight(rows: Row[]): number | null {
  const w = rows.map((r) => r.weight).filter((v): v is number => typeof v === "number");
  return w.length ? w.reduce((a, b) => a + b, 0) : null;
}
