import { describe, expect, it } from "vitest";
import { addedText, byGroup, defaultGroup, groupCounts, togglePick } from "./watch";

describe("自选分组", () => {
  it("勾选和取消，不改原对象", () => {
    const a = { "600519.SH": "甲" };
    const b = togglePick(a, "000333.SZ", "乙");
    expect(b).toEqual({ "600519.SH": "甲", "000333.SZ": "乙" });
    expect(togglePick(b, "600519.SH", "甲")).toEqual({ "000333.SZ": "乙" });
    expect(a).toEqual({ "600519.SH": "甲" });
  });
  it("季报名单默认进财报线索，其他名单默认进观察", () => {
    expect(defaultGroup("quarterly")).toBe("财报线索");
    expect(defaultGroup("low")).toBe("观察");
  });
  it("按分组筛：未分组单独一档，覆盖池里没进自选的只在全部里出现", () => {
    const rows = [{ code: "a", pools: ["自选"], group: "核心跟踪" }, { code: "b", pools: ["自选", "覆盖池"], group: "" }, { code: "c", pools: ["覆盖池"], group: "" }];
    const codes = (g: string) => byGroup(rows, g).map((r) => r.code).join("");
    expect([codes("全部"), codes("核心跟踪"), codes("未分组"), codes("观察")]).toEqual(["abc", "a", "b", ""]);
    expect(groupCounts(rows)).toEqual([["全部", 3], ["核心跟踪", 1], ["财报线索", 0], ["观察", 0], ["未分组", 1]]);
  });
  it("手改出来的分组名也列出来，不会找不到", () => {
    const rows = [{ code: "a", pools: ["自选"], group: "新能源" }];
    expect(groupCounts(rows).map(([k]) => k)).toContain("新能源");
  });
  it("加完说清楚新加几只、几只本来就在", () => {
    expect(addedText({ added: ["a", "b"], kept: [] }, "观察")).toBe("已加入自选 2 只（观察）");
    expect(addedText({ added: ["a"], kept: ["b"] }, "观察")).toBe("已加入自选 1 只（观察）；1 只本来就在自选里，已有的分组不变");
    expect(addedText({ added: [], kept: ["b"] }, "观察")).toBe("1 只本来就在自选里，已有的分组不变");
  });
});
