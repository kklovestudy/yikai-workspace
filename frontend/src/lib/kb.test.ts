import { describe, expect, it } from "vitest";
import type { Catalyst, RatingRow } from "../api/kb";
import { dirClass, dirText, groupByMonth, sortRatings, targetText, upsideText } from "./kb";
import { preprocess, renderMd } from "./md";

const ctx = { vault: "食饮", folder: "甲公司_600001.SH" };

describe("md", () => {
  it("双链变普通文字，图片走库内代理", () => {
    const s = preprocess("见 [[纪要|会议纪要]] 和 [[资料索引#A]]，图 ![[chart.png]]，附件 ![[模型.xlsx]]", ctx);
    expect(s).toContain("见 会议纪要 和 资料索引");
    expect(s).toContain("/api/kb/asset?vault=%E9%A3%9F%E9%A5%AE&path=");
    expect(s).toContain("〔附件：模型.xlsx〕");
  });
  it("库里的原始 HTML 和 javascript: 链接不执行", () => {
    const h = renderMd('<script>alert(1)</script> [x](javascript:alert(1)) ![a](img/a.png)', ctx);
    expect(h).not.toContain("<script>");
    expect(h).not.toContain('href="javascript:');
    expect(h).toContain("/api/kb/asset?vault=");
  });
  it("相对链接和指向库内资源的链接去掉，只留文字（防同源打开带脚本的 SVG）", () => {
    const h = renderMd(
      "[恶意](/api/kb/asset?vault=x&path=evil.svg) [相对](evil.svg) [上级](../a.svg) [协议相对](//evil.com/a.svg) [外链](https://example.com) [库](obsidian://open?vault=x)",
      ctx,
    );
    expect(h).not.toContain('href="/api/kb/asset');
    expect(h).not.toContain('href="evil.svg"');
    expect(h).not.toContain('href="../a.svg"');
    expect(h).not.toContain('href="//evil.com');
    expect(h).toContain("恶意");
    expect(h).toContain("相对");
    expect(h).toContain('href="https://example.com" target="_blank" rel="noopener noreferrer"');
    expect(h).toContain('href="obsidian://open?vault=x"');
    expect((h.match(/<a /g) || []).length).toBe((h.match(/<\/a>/g) || []).length);
    // 图片仍可用相对路径，改走只读代理
    expect(renderMd("![图](assets/a.svg)", ctx)).toContain('src="/api/kb/asset?vault=');
  });
  it("提示框按引用块显示，表格照常渲染", () => {
    const h = renderMd("> [!note] 注意\n\n| a | b |\n| - | - |\n| 1 | 2 |", ctx);
    expect(h).toContain("<blockquote>");
    expect(h).toContain("<strong>note</strong>");
    expect(h).toContain("<table>");
  });
});

describe("kb", () => {
  it("影响方向：规范值原样，不规范的取短语", () => {
    expect(dirText("正面", "正面（x）")).toBe("正面");
    expect(dirText("", "中性偏正面（单季改善），但……")).toBe("中性偏正面");
    expect(dirClass("")).toBe("u");
    expect(upsideText(0.123)).toBe("+12.3%");
    expect(upsideText(null)).toBe("-");
    expect(upsideText(null, "疑似除权，不计算空间：……")).toBe("除权待核对");
    expect(targetText({ target_raw: "30-35", target_adj: 16.25, target_factor: 2 })).toBe("30-35（除权折算 16.25）");
    expect(targetText({ target_raw: "30-35", target_adj: 32.5, target_factor: 1 })).toBe("30-35");
    expect(targetText({ target_raw: "", target_adj: null, target_factor: 1 })).toBe("-");
  });
  it("评级表排序：空值排最后", () => {
    const rows = [{ company: "a", upside: null }, { company: "b", upside: 0.2 }, { company: "c", upside: -0.1 }] as RatingRow[];
    expect(sortRatings(rows, "upside", -1).map((r) => r.company)).toEqual(["b", "c", "a"]);
    expect(sortRatings(rows, "upside", 1).map((r) => r.company)).toEqual(["c", "b", "a"]);
  });
  it("催化剂按截止月分组，读不出日期的放最后", () => {
    const rows = [{ due: "" }, { due: "2026-12-31" }, { due: "2026-10-31" }] as Catalyst[];
    expect(groupByMonth(rows).map(([k]) => k)).toEqual(["2026-10 前", "2026-12 前", "日期待定"]);
  });
});
