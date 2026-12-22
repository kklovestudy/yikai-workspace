// 研究知识库的显示小函数：评级 / 影响方向的颜色类、现价与空间、未更新天数。页面和单元测试共用。
// 评级、影响方向属于“非涨跌语义”，不用红涨绿跌（PRD 8），用另一套颜色。
import type { Catalyst, RatingRow } from "../api/kb";

export function ratingClass(r: string): string {
  if (r === "Buy") return "rb";
  if (r === "Sell") return "a";
  return "b";
}

export function dirClass(d: string): string {
  if (d === "正面") return "rb";
  if (d === "负面") return "a";
  if (d === "中性") return "b";
  return "u"; // 不是 正面/中性/负面 的原文，虚线框显示
}

/** 影响方向的显示文字：规范值原样；不规范的取原文括号前的短语（如“中性偏正面”）。 */
export function dirText(d: string, raw: string): string {
  if (d) return d;
  const s = (raw || "").split("\n")[0].replace(/\*\*/g, "").split(/[（(，,。；;—]/)[0].trim();
  return s ? (s.length > 8 ? `${s.slice(0, 8)}…` : s) : "未填";
}

export function priceText(px: number | null, cur: string | null): string {
  return px == null ? "-" : `${px.toFixed(2)}${cur && cur !== "CNY" ? ` ${cur}` : ""}`;
}

export function upsideText(u: number | null, note?: string | null): string {
  // 评级日之后的除权折算不了时后端不给空间，显示原因而不是“-”
  if (u == null && note?.startsWith("疑似除权")) return "除权待核对";
  return u == null ? "-" : `${u > 0 ? "+" : ""}${(u * 100).toFixed(1)}%`;
}

/** 目标价的显示：评级日之后有送转、拆股时，在笔记原值后面写出折算到现价口径的值。 */
export function targetText(r: Pick<RatingRow, "target_raw" | "target_adj" | "target_factor">): string {
  if (!r.target_raw) return "-";
  return r.target_factor && r.target_factor !== 1 && r.target_adj != null
    ? `${r.target_raw}（除权折算 ${r.target_adj.toFixed(2)}）` : r.target_raw;
}

export function fmtDays(d: number | null): string {
  if (d == null) return "未填日期";
  if (d <= 0) return "今天";
  return `${d} 天前`;
}

export type RatingSort = "upside" | "rating_date" | "last_updated" | "company";

/** 评级表排序：空间、评级日期、最后更新（PRD 7），空值排最后。 */
export function sortRatings(rows: RatingRow[], key: RatingSort, dir: 1 | -1): RatingRow[] {
  const val = (r: RatingRow): number | string | null => {
    switch (key) {
      case "upside":
        return r.upside;
      case "rating_date":
        return r.rating_date || null;
      case "last_updated":
        return r.last_updated || null;
      default:
        return r.company;
    }
  };
  return [...rows].sort((a, b) => {
    const x = val(a);
    const y = val(b);
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    return (x < y ? -1 : x > y ? 1 : 0) * dir;
  });
}

/** 催化剂日历按截止月分组（“2026H2”“2026 年内”归到 12 月）：键为 YYYY-MM，读不出日期的归“日期待定”。 */
export function groupByMonth(rows: Catalyst[]): [string, Catalyst[]][] {
  const m = new Map<string, Catalyst[]>();
  const sorted = [...rows].sort((a, b) => (a.due || "9999").localeCompare(b.due || "9999"));
  for (const r of sorted) {
    const k = r.due ? `${r.due.slice(0, 7)} 前` : "日期待定";
    if (!m.has(k)) m.set(k, []);
    m.get(k)!.push(r);
  }
  return [...m.entries()];
}
