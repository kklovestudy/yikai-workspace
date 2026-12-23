import { describe, expect, it } from "vitest";
import { byPool, filledCols, paramText, staleNote, totalWeight } from "./quant";

const rows = [
  { code: "a", 状态: "入选", weight: 0.5 },
  { code: "b", 状态: "候补：名次靠后", weight: null },
  { code: "c", 状态: "入选", weight: 0.25 },
  { code: "d", 状态: "观察：高增长", weight: null },
];

describe("量化策略", () => {
  it("财务数据比名单新时提醒重算", () => {
    expect(staleNote("2026-12-21", "2026-12-22")).toContain("2026-12-22");
    expect(staleNote("2026-12-22", "2026-12-22")).toBe("");
    expect(staleNote("2026-12-22", undefined)).toBe("");
  });

  it("默认只看入选，候补、观察和全部可以切换", () => {
    const codes = (p: string) => byPool(rows, p).map((r) => r.code).join("");
    expect([codes(""), codes("cand"), codes("watch"), codes("all")]).toEqual(["ac", "b", "d", "abcd"]);
  });
  it("一个数都没有的列不显示；一行都没有时列照旧", () => {
    const cols = [{ key: "code" }, { key: "weight" }];
    expect(filledCols(cols, byPool(rows, "watch"))).toEqual([{ key: "code" }]);
    expect(filledCols(cols, rows)).toEqual(cols);
    expect(filledCols(cols, [])).toEqual(cols);
  });
  it("权重合计跳过没有权重的；都没有时为空，不显示 0", () => {
    expect(totalWeight(rows)).toBe(0.75);
    expect(totalWeight([rows[1]])).toBeNull();
  });
  it("参数值", () => {
    expect([paramText(30000000), paramText(0.75), paramText("月末")]).toEqual(["30,000,000", "0.75", "月末"]);
  });
});
