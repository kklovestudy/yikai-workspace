import { describe, expect, it } from "vitest";
import { migrateUi, resolveTheme, toggleHidden } from "./ui";

describe("界面偏好", () => {
  it("默认浅色；更早版本存的色系不沿用", () => {
    expect(migrateUi({ theme: "dark", pal: "green", collapsed: true }, 1)).toMatchObject({ theme: "light", density: "dense", peek: true });
    expect(migrateUi(undefined, 0)).toMatchObject({ theme: "light" });
  });

  it("v2 存的深色是当时的默认值：换成浅色，其余偏好保留", () => {
    expect(migrateUi({ theme: "dark", density: "cozy", hidden: { low: ["PB"] } }, 2))
      .toMatchObject({ theme: "light", density: "cozy", hidden: { low: ["PB"] } });
    expect(migrateUi({ theme: "system" }, 2)).toMatchObject({ theme: "system" });
  });

  it("新版本里自己选的保留，后加的偏好用默认值", () => {
    expect(migrateUi({ theme: "dark", peek: false }, 3)).toMatchObject({ theme: "dark", peek: false, density: "dense", hidden: {} });
  });

  it("跟随系统时按系统的深浅色，自己选了就不跟", () => {
    expect(resolveTheme("system", true)).toBe("light");
    expect(resolveTheme("system", false)).toBe("dark");
    expect(resolveTheme("dark", true)).toBe("dark");
  });

  it("隐藏的列按名单分开记，再点一次恢复", () => {
    const a = toggleHidden({}, "low", "PB");
    expect(a).toEqual({ low: ["PB"] });
    expect(toggleHidden(a, "real", "PB")).toEqual({ low: ["PB"], real: ["PB"] });
    expect(toggleHidden(a, "low", "PB")).toEqual({ low: [] });
  });
});
