import { describe, expect, it } from "vitest";
import { peekCode, stepCode } from "./peek";

const codes = ["a", "b", "c"];

describe("名单旁的预览", () => {
  it("选中的被筛掉后回到第一只，空名单不预览", () => {
    expect(peekCode(codes, "b")).toBe("b");
    expect(peekCode(codes, "x")).toBe("a");
    expect(peekCode(codes, null)).toBe("a");
    expect(peekCode([], "a")).toBeNull();
  });

  it("上下键逐只移动，到头停住", () => {
    expect(stepCode(codes, null, 1)).toBe("b");
    expect(stepCode(codes, "c", 1)).toBe("c");
    expect(stepCode(codes, "a", -1)).toBe("a");
    expect(stepCode([], null, 1)).toBeNull();
  });
});
