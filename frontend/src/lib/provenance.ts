// 个股页“数据日期”条和榜单现价日期：每类数字是哪天的、从哪来的，哪些本该同一天却没对上。
// 只整理后端已经给出的日期，不推算；没有日期就写未知，不拿别的日期顶替。
import type { StockPayload } from "../api/fin";
import type { RatingRow } from "../api/kb";
import type { QuotePayload } from "../api/mkt";

export interface DataSource {
  item: string;
  /** null = 数据里没有日期 */
  date: string | null;
  source: string;
  /** 比收盘日早几天；财报这类报告期、没有收盘价或没有日期时为 null */
  lag: number | null;
}

type Profile = Pick<RatingRow, "vault" | "target_raw" | "rating_date" | "price" | "price_date" | "price_source">;

const day = (v: unknown) => (v ? String(v).slice(0, 10) : null);
const daysBetween = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 86_400_000);

const SOURCE_NAMES: Record<string, string> = { eastmoney: "东方财富", tencent: "腾讯", sina: "新浪", chinamoney: "中国货币网" };

/** 取数模块存的是英文代号，页面显示中文名；认不出的原样显示。 */
export function sourceName(s?: string | null): string {
  return s ? s.replace(/[a-z]+/g, (w) => SOURCE_NAMES[w] ?? w) : "来源未知";
}

const VAL = "PE-TTM、PB-MRQ";
const CAP = "总市值、PB、动态PE";

/** 页头估值这一栏的日期：按收盘联动时是收盘日，沿用快照时是快照日。 */
function headBasis(d: StockPayload): { date: string | null; source: string } {
  const lv = d.live;
  if (lv && !lv.fallback && lv.ratio != null) return { date: lv.date, source: "wb 快照按收盘联动" };
  return { date: day(d.meta.数据日期?.行情快照日), source: "wb 行情快照" };
}

export function stockSources(d?: StockPayload, q?: QuotePayload, p?: Profile): DataSource[] {
  const base = q?.last?.date ?? null;
  const out: DataSource[] = [];
  const add = (item: string, date: string | null, source: string, period = false) =>
    out.push({ item, date, source, lag: period || !date || !base ? null : daysBetween(date, base) });
  if (q?.last) add("收盘价", q.last.date, sourceName(q.last.source));
  if (q?.valuation) add(VAL, day(q.valuation.date), sourceName(q.valuation.source));
  const fx = q?.currency === "HKD" ? q.fx?.["HKD/CNY"] : undefined;
  if (fx) add("汇率 HKD/CNY", day(fx.date), `${sourceName(fx.source)}${fx.kind}`);
  if (d?.main) {
    const h = headBasis(d);
    add(CAP, h.date, h.source);
    add("一致预期", day(d.meta.数据日期?.一致预期日期), "wb 财务结果");
    const own = day(d.quarterly?.period);
    add("财报", own ?? day(d.meta.数据日期?.财务最新报告期), own ? "wb 财务结果，报告期" : "wb 财务结果，全库最新报告期", true);
  }
  if (d?.chip) add("筹码结构", day(d.chip.main.A股报告期 ?? d.chip.main.南向季末), "wb 筹码结果，报告期", true);
  if (p?.target_raw) add("目标价", day(p.rating_date), `Obsidian ${p.vault}库`);
  return out;
}

/** 本该和收盘价同一天、实际不是的数字。一致预期、财报、目标价本来就不是每天更新，只列日期，不在这里提示。 */
export function dateGaps(d?: StockPayload, q?: QuotePayload, p?: Profile): string[] {
  const base = q?.last?.date;
  if (!base) return [];
  const gap = (what: string, date: string | null) =>
    date && date !== base ? [`${what} 是 ${date} 的，收盘价是 ${base} 的`] : [];
  return [
    ...gap(VAL, day(q?.valuation?.date)),
    ...(d?.main ? gap(CAP, headBasis(d).date) : []),
    ...(p?.price != null ? gap("研究结论里的现价和空间", day(p.price_date)) : []),
  ];
}

/** 榜单现价下面的小字日期；比全表最新日期旧的标出来。跨年时写全年份。 */
export function priceDay(date?: string | null, latest?: string | null): { text: string; old: boolean } | null {
  if (!date) return null;
  const sameYear = !latest || date.slice(0, 4) === latest.slice(0, 4);
  return { text: sameYear ? date.slice(5) : date, old: !!latest && date < latest };
}
