import { describe, expect, it } from "vitest";
import { compareDev } from "./logbias";

const values = [3, null, 12, -6];
const sorted = (dir: number) => [...values].sort((a, b) => compareDev(a, b, dir));

describe("行业偏离度表排序", () => {
  it("箭头向下（默认）从大到小", () => {
    expect(sorted(-1)).toEqual([12, 3, -6, null]);
  });
  it("箭头向上从小到大，缺数仍在最后", () => {
    expect(sorted(1)).toEqual([-6, 3, 12, null]);
  });
});
