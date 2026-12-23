import { describe, expect, it } from "vitest";
import { assetUrl, renderMd } from "./md";

const ctx = { vault: "库", folder: "公司" };

describe("文件名带 % 的图片", () => {
  it("不抛错，按原样当文件名", () => {
    expect(assetUrl(ctx, "毛利率50%.png")).toBe(`/api/kb/asset?vault=${encodeURIComponent("库")}&path=${encodeURIComponent("公司/毛利率50%.png")}`);
    expect(() => renderMd("![[毛利率50%.png]]", ctx)).not.toThrow();
    expect(renderMd("![[毛利率50%.png]]", ctx)).toContain("<img");
  });

  it("普通写法和链接里的百分号转义照常解开", () => {
    expect(assetUrl(ctx, "./a%20b.png")).toContain(encodeURIComponent("公司/a b.png"));
    expect(() => renderMd("![图](份额%FF.png)", ctx)).not.toThrow();
  });
});
