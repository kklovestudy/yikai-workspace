import { describe, expect, it } from "vitest";
import { barWidth, applyFilter, beatTag, fmt, sortRows, toCsv } from "./fin";

const rows = [
  { code: "600519.SH", name: "贵州茅台", sw_l1: "食品饮料", market_cap: 18000, PB: 7 },
  { code: "601398.SH", name: "工商银行", sw_l1: "银行", market_cap: 29000, PB: null },
  { code: "000333.SZ", name: "美的集团", sw_l1: "家用电器", market_cap: 5600, PB: 3.2 },
];

describe("fmt", () => {
  it("比例、倍数、亿元、标志", () => {
    expect(fmt(0.1234, "pct")).toBe("12.3%");
    expect(fmt(0.05, "spct")).toBe("+5.0%");
    expect(fmt(-0.0012, "pp")).toBe("-0.12pct");
    expect(fmt(12345.6, "yi")).toBe("12,346");
    expect(fmt(12.34, "yi")).toBe("12.3");
    expect(fmt(null, "x")).toBe("-");
    expect(fmt(1, "flag")).toBe("●");
    expect(fmt(0, "flag")).toBe("");
  });
});

describe("名单过滤与排序", () => {
  it("代码、简称、行业、市值", () => {
    expect(applyFilter(rows, { q: "600519", ind: "", mcap: 0 }).map((r) => r.name)).toEqual(["贵州茅台"]);
    expect(applyFilter(rows, { q: "工商", ind: "", mcap: 0 })).toHaveLength(1);
    expect(applyFilter(rows, { q: "", ind: "银行", mcap: 0 })).toHaveLength(1);
    expect(applyFilter(rows, { q: "", ind: "", mcap: 10000 })).toHaveLength(2);
  });
  it("dir=0 保持默认顺序；空值排最后", () => {
    expect(sortRows(rows, "PB", 0)).toBe(rows);
    expect(sortRows(rows, "PB", 1).map((r) => r.code)).toEqual(["000333.SZ", "600519.SH", "601398.SH"]);
    expect(sortRows(rows, "PB", -1).map((r) => r.code)).toEqual(["600519.SH", "000333.SZ", "601398.SH"]);
    expect(sortRows(rows, "name", 1)[0].name).toBe("工商银行");
  });
});

describe("导出与标签", () => {
  it("CSV 带 BOM、代码不丢前导零、比例保留小数", () => {
    const csv = toCsv([{ code: "000333.SZ", name: "美的,集团", PB: 0.5 }], [
      { key: "code", label: "代码", fmt: "text" },
      { key: "name", label: "名称", fmt: "text" },
      { key: "PB", label: "PB", fmt: "x" },
    ]);
    expect(csv.startsWith("\ufeff代码,名称,PB")).toBe(true);
    expect(csv).toContain('000333.SZ,"美的,集团",0.5');
  });
  it("季报超预期", () => {
    expect(beatTag(1.1)).toBe("超预期");
    expect(beatTag(0.9)).toBe("不及预期");
    expect(beatTag(1)).toBe("符合预期");
    expect(beatTag(null)).toBe("");
    expect(beatTag(1.1, 0.2)).toBe("符合预期");
    expect(beatTag(0.7, 0.2)).toBe("不及预期");
    expect(beatTag(1.3, null)).toBe("");
  });
});

describe("行内数据条", () => {
  it("刻度固定：分位满格 100%，合理PB÷PB 满格 2 倍，超过按满格", () => {
    expect(barWidth("PB分位", 0.25)).toBe(0.25);
    expect(barWidth("合理比实际", 1)).toBe(0.5);
    expect(barWidth("合理比实际", 3.4)).toBe(1);
  });
  it("空值、负数和没有数据条的列不画", () => {
    expect(barWidth("PB分位", null)).toBeNull();
    expect(barWidth("净现金/总市值", -0.2)).toBeNull();
    expect(barWidth("PB", 0.8)).toBeNull();
  });
});
