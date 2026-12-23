import { expect, it } from "vitest";
import { navKey } from "./nav";

it("量化策略和财务筛选分开亮，个股页归财务筛选", () => {
  expect(navKey("/", "")).toBe("home");
  expect(navKey("/screen", "")).toBe("screen");
  expect(navKey("/screen", "?tab=quant")).toBe("quant");
  expect(navKey("/stock/600519.SH", "?tab=fin")).toBe("screen");
  expect(navKey("/board/rotation", "")).toBe("board");
});
