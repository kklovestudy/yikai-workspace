import { describe, expect, it } from "vitest";
import { nextTheme, resolveTheme } from "./ui";

describe("深浅色", () => {
  it("跟随系统时按系统设置显示", () => {
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
  });

  it("手动设置优先于系统", () => {
    expect(resolveTheme("light", true)).toBe("light");
    expect(resolveTheme("dark", false)).toBe("dark");
  });

  it("切换以当前实际显示为准取反", () => {
    expect(nextTheme("system", true)).toBe("light");
    expect(nextTheme("system", false)).toBe("dark");
    expect(nextTheme("dark", false)).toBe("light");
  });
});
