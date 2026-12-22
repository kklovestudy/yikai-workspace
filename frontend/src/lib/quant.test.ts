import { describe, expect, it } from "vitest";
import { byPool, paramText, totalWeight } from "./quant";

const rows = [
  { code: "a", 状态: "入选", weight: 0.5 },
  { code: "b", 状态: "候补：名次靠后", weight: null },
  { code: "c", 状态: "入选", weight: 0.25 },
];

describe("量化策略", () => {
  it("默认只看入选，候补和全部可以切换", () => {
    const codes = (p: string) => byPool(rows, p).map((r) => r.code).join("");
    expect([codes(""), codes("cand"), codes("all")]).toEqual(["ac", "b", "abc"]);
  });
  it("权重合计跳过没有权重的；都没有时为空，不显示 0", () => {
    expect(totalWeight(rows)).toBe(0.75);
    expect(totalWeight([rows[1]])).toBeNull();
  });
  it("参数值", () => {
    expect([paramText(30000000), paramText(0.75), paramText("月末")]).toEqual(["30,000,000", "0.75", "月末"]);
  });
});
