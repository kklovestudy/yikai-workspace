import { describe, expect, it } from "vitest";
import type { Signals } from "../api/board";
import { headline } from "./headline";

const tag = (key: "mid" | "hot" | "dip" | "none", text: string) => ({ key, text });
function sig(over: { temp?: number; label?: string; erp?: number | null; stopPct?: number | null; stop?: number; hot?: number; g1?: ReturnType<typeof tag> | null; g2?: ReturnType<typeof tag> | null } = {}): Signals {
  const o = { temp: 10, label: "偏冷", erp: 100 as number | null, stopPct: 60 as number | null, stop: 4, hot: 0, g1: tag("mid", "中性区间") as ReturnType<typeof tag> | null, g2: tag("mid", "中性区间") as ReturnType<typeof tag> | null, ...over };
  return {
    asof: "2026-12-23",
    thermo: { value: o.temp, label: o.label, parts: { valuation: 0, breadth: 0, momentum: 0 } },
    erp: { value: 57.36, prev: null, pct: o.erp, date: "2026-12-23" },
    logbias: { date: "2026-12-23", stoploss: o.stop, overheated: o.hot, stop_pct: o.stopPct, total: o.stopPct == null ? 0 : 7, mainline: 0, prev_hot: 0, prev_stop: 0, hot_names: [], stop_names: [] },
    odds: { g1: o.g1 && { tag: o.g1 }, g2: o.g2 && { tag: o.g2 } },
  } as unknown as Signals;
}

describe("首页结论大标题", () => {
  it("写市场温度和跌破止损线的行业数", () => {
    const h = headline(sig(), false);
    expect(h.title).toBe("市场偏冷，四个行业跌破止损线");
    expect(h.lead).toBe("综合温度 10。估值分位偏便宜，行业广度偏弱；风格两项都在中性区间。");
  });

  it("没有跌破的就说过热的，都没有就照实说", () => {
    expect(headline(sig({ label: "偏热", stop: 0, hot: 2 }), false).title).toBe("市场偏热，两个行业过热");
    expect(headline(sig({ label: "中性", stop: 0 }), false).title).toBe("市场温度中性，没有行业跌破止损线");
    expect(headline(sig({ stop: 12 }), false).title).toBe("市场偏冷，12 个行业跌破止损线");
  });

  it("数据过期时标题带上数据日期", () => {
    expect(headline(sig(), true).title).toBe("截至 12-23：市场偏冷，四个行业跌破止损线");
  });

  it("缺数据写明缺什么，不当成中性", () => {
    const h = headline(sig({ erp: null, stopPct: null, stop: 0, g1: null, g2: tag("hot", "偏贵（>P90）") }), false);
    expect(h.title).toBe("市场偏冷，行业广度没有数据");
    expect(h.lead).toBe("综合温度 10。估值分位没有数据，行业广度没有数据；成长/价值没有数据，双创50/红利偏贵（>P90）。");
  });

  const system = { head: "估值偏便宜，未来一年趋势性下跌", run: "60%", guard: true, direction: "趋势性下跌", stage: "VIII", style: "价值红利", data_date: "2026-12-23" };

  it("有投资体系结论时用它做标题，温度和行业放到导语", () => {
    const h = headline(sig(), false, system);
    expect(h.title).toBe("估值偏便宜，未来一年趋势性下跌");
    expect(h.lead).toBe("执行仓位 60%，极度防御；牛熊第 VIII 段；风格价值红利。市场偏冷（综合温度 10），四个行业跌破止损线。");
    expect(headline(sig(), true, { ...system, guard: false, style: null }).title).toBe("截至 12-23：估值偏便宜，未来一年趋势性下跌");
    expect(headline(sig(), false, { ...system, guard: false, style: null }).lead).toMatch(/^执行仓位 60%；牛熊第 VIII 段。/);
  });

  it("投资体系结论比看板旧时不用它", () => {
    expect(headline(sig(), false, { ...system, data_date: "2026-12-20" }).title).toBe("市场偏冷，四个行业跌破止损线");
  });

  it("看板还没生成时不下结论", () => {
    expect(headline(null, false).title).toBe("还没有当天结论");
  });
});
