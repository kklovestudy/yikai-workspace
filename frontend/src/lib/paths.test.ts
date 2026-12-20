import { describe, expect, it } from "vitest";
import { ancestors, baseName, parentOf } from "./paths";

describe("parentOf", () => {
  it("盘符根目录下的文件返回 D:\\ 而不是 D:", () => {
    expect(parentOf("D:\\database01.xlsx")).toBe("D:\\");
    expect(parentOf("D:/database01.xlsx")).toBe("D:\\");
  });
  it("盘符根再往上回到盘符列表", () => {
    expect(parentOf("D:\\")).toBeNull();
    expect(parentOf("D:")).toBeNull();
  });
  it("普通多级路径", () => {
    expect(parentOf("D:\\Claude Workspace\\财务工作台\\")).toBe("D:\\Claude Workspace");
    expect(parentOf("/home/a/b")).toBe("/home/a");
    expect(parentOf("/home")).toBe("/");
    expect(parentOf("/")).toBeNull();
  });
  it("网络共享根", () => {
    expect(parentOf("\\\\nas\\share\\a")).toBe("\\\\nas\\share");
    expect(parentOf("\\\\nas\\share")).toBeNull();
  });
});

describe("ancestors", () => {
  it("逐级往上直到盘符根", () => {
    expect(ancestors("D:\\a\\b\\c.xlsx")).toEqual(["D:\\a\\b\\c.xlsx", "D:\\a\\b", "D:\\a", "D:\\"]);
  });
});

it("baseName", () => {
  expect(baseName("D:\\Obsidian\\食饮库\\")).toBe("食饮库");
});
