import { describe, expect, it } from "vitest";
import type { StockPayload } from "../api/fin";
import type { RatingRow } from "../api/kb";
import type { QuotePayload } from "../api/mkt";
import { dateGaps, priceDay, sourceName, stockSources } from "./provenance";

const fin = (live: object | null, qPeriod: string | null = "2026-09-30") => ({
  meta: { 数据日期: { 行情快照日: "2026-12-04", 一致预期日期: "2026-12-03", 财务最新报告期: "2026-09-30" } },
  main: { PB: 1 },
  quarterly: qPeriod ? { period: qPeriod } : null,
  chip: { main: { A股报告期: "2026-06-30" }, series: null, holders: null },
  live,
}) as unknown as StockPayload;
const live = { date: "2026-12-21", fallback: false, ratio: 1.1 };
const quote = (over: object = {}) => ({
  currency: "CNY",
  last: { date: "2026-12-21", close: 10, source: "tencent" },
  valuation: { date: "2026-12-21", source: "eastmoney", primary: true },
  fx: { "HKD/CNY": { rate: 0.9, date: "2026-12-21", kind: "中间价", source: "chinamoney" } },
  hk: null,
  ...over,
}) as unknown as QuotePayload;
const prof = (over: object = {}) => ({
  vault: "食饮", target_raw: "12", rating_date: "2026-09-22", price: 10, price_date: "2026-12-21", price_source: "行情取数（腾讯）", ...over,
}) as unknown as RatingRow;
const get = (xs: ReturnType<typeof stockSources>, item: string) => xs.find((x) => x.item === item);

describe("来源和日期", () => {
  it("每类数字都有日期和来源，并写出比收盘日早几天", () => {
    const xs = stockSources(fin(live), quote(), prof());
    expect(xs.map((x) => x.item)).toEqual(["收盘价", "PE-TTM、PB-MRQ", "总市值、PB、动态PE", "一致预期", "财报", "筹码结构", "目标价"]);
    expect(get(xs, "收盘价")).toMatchObject({ date: "2026-12-21", source: "腾讯", lag: 0 });
    expect(get(xs, "一致预期")).toMatchObject({ date: "2026-12-03", lag: 18 });
    expect(get(xs, "目标价")).toMatchObject({ date: "2026-09-22", source: "Obsidian 食饮库", lag: 90 });
    expect(dateGaps(fin(live), quote(), prof())).toEqual([]);
  });
  it("财报是报告期，不算早几天；这只股票没有季报时退回全库最新报告期并写明", () => {
    expect(get(stockSources(fin(live), quote()), "财报")).toMatchObject({ date: "2026-09-30", lag: null });
    expect(get(stockSources(fin(live, null), quote()), "财报")?.source).toContain("全库最新");
  });
  it("没有日期的写成日期未知，不拿别的日期顶替", () => {
    const xs = stockSources(fin(live), quote(), prof({ rating_date: "" }));
    expect(get(xs, "目标价")).toMatchObject({ date: null, lag: null });
  });
  it("没有的数据不列", () => {
    expect(stockSources(undefined, undefined, undefined)).toEqual([]);
    expect(stockSources(undefined, quote({ valuation: null })).map((x) => x.item)).toEqual(["收盘价"]);
    expect(get(stockSources(fin(live), quote(), prof({ target_raw: "" })), "目标价")).toBeUndefined();
  });
  it("港股列出汇率日期", () => {
    expect(get(stockSources(undefined, quote({ currency: "HKD" })), "汇率 HKD/CNY")).toMatchObject({ date: "2026-12-21", source: "中国货币网中间价" });
  });
  it("应当同一天的数字不是同一天时，说清楚哪两个对不上", () => {
    const g = dateGaps(fin({ date: "2026-12-04", fallback: true, ratio: null }), quote({ valuation: { date: "2026-12-18", source: "腾讯", primary: false } }), prof({ price_date: "2026-12-17", price_source: "财务数据库快照" }));
    expect(g).toHaveLength(3);
    expect(g[0]).toContain("PE-TTM、PB-MRQ 是 2026-12-18 的，收盘价是 2026-12-21 的");
    expect(g[1]).toContain("总市值、PB、动态PE 是 2026-12-04 的");
    expect(g[2]).toContain("研究结论里的现价和空间 是 2026-12-17 的");
  });
  it("来源写中文名，括号里的代号也换掉，认不出的原样显示", () => {
    expect(sourceName("eastmoney")).toBe("东方财富");
    expect(sourceName("行情取数（tencent）")).toBe("行情取数（腾讯）");
    expect(sourceName("财务数据库快照")).toBe("财务数据库快照");
    expect(sourceName("other")).toBe("other");
    expect(sourceName(null)).toBe("来源未知");
  });
  it("没有收盘价时不比较", () => {
    expect(dateGaps(fin(null), quote({ last: null }), prof())).toEqual([]);
  });
  it("榜单里的现价日期：与全表最新不同的标出来", () => {
    expect(priceDay("2026-12-21", "2026-12-21")).toEqual({ text: "12-21", old: false });
    expect(priceDay("2026-12-04", "2026-12-21")).toEqual({ text: "12-04", old: true });
    expect(priceDay("2025-12-31", "2026-01-05")).toEqual({ text: "2025-12-31", old: true });
    expect(priceDay(null, "2026-12-21")).toBeNull();
  });
});
