// 量化策略页签的纯函数。
import type { Row } from "../api/fin";

export type Pool = "" | "cand" | "all"; // 空：只看入选

export const isPicked = (r: Row) => String(r.状态 ?? "").startsWith("入选");

export function byPool(rows: Row[], pool: string): Row[] {
  if (pool === "all") return rows;
  return rows.filter((r) => isPicked(r) === (pool !== "cand"));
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
