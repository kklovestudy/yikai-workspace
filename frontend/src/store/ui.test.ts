import { describe, expect, it } from "vitest";
import { migrateUi } from "./ui";

describe("界面偏好", () => {
  it("旧版本存的色系和浅色不沿用，换成深色终端", () => {
    expect(migrateUi({ theme: "light", pal: "green", collapsed: true }, 1)).toEqual({ theme: "dark", peek: true });
    expect(migrateUi(undefined, 0)).toEqual({ theme: "dark", peek: true });
  });

  it("新版本里自己选的浅色和收起预览保留", () => {
    expect(migrateUi({ theme: "light", peek: false }, 2)).toEqual({ theme: "light", peek: false });
  });
});
