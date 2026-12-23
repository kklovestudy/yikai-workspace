import { describe, expect, it } from "vitest";
import type { ParamItem } from "../api/fin";
import { bizDiff, paramDiff } from "./params";

const item = (key: string, value: string | number, kind: ParamItem["kind"] = "number"): ParamItem =>
  ({ group: "", key, name: key, note: "", kind, value, default: value });

describe("参数改动", () => {
  it("只留和现在不同的", () => {
    const items = [item("N", 7), item("r_low", 0.08), item("rate_auto", "是", "bool"), item("g", 0)];
    expect(paramDiff(items, { N: "7", r_low: " 0.080 ", rate_auto: "否" })).toEqual({ rate_auto: "否" });
    expect(paramDiff(items, { N: "", g: "" })).toEqual({ N: "", g: "" }); // 清空要报错，不能当成 0
  });
  it("商业模式：同一家填代码或简称都认得", () => {
    const now = [{ code: "600519.SH", name: "样本甲", model: "品牌消费" }];
    expect(bizDiff(now, { "600519.sh": "品牌消费", 样本甲: "品牌消费", "000333.SZ": "" })).toEqual({});
    expect(bizDiff(now, { "600519.SH": "", 样本乙: "金融" })).toEqual({ "600519.SH": "", 样本乙: "金融" });
  });
});
