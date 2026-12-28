import { expect, test } from "vitest";
import type { BoardPage } from "../api/board";
import { panelIds, panelLink, tabOf, TABS } from "./layout";
import { mergeLegacy } from "./legacy";

test("每个面板只放在一个页签里", () => {
  const all = TABS.flatMap((t) => panelIds(t.items));
  expect(new Set(all).size).toBe(all.length);
});

test("按面板找页签，搬了页签的图链接跟着走", () => {
  expect(tabOf("m5")).toBe("style");
  expect(tabOf("n5")).toBe("thematic");
  expect(tabOf("k12")).toBe("style"); // 折叠区里的也算
  expect(panelLink("n0")).toEqual({ to: "/board/trend", state: { panel: "n0" } });
});

function page(key: string, series: Record<string, unknown>, meta: Record<string, unknown>): BoardPage {
  return { key, series, tables: {}, charts: { panels: [], meta } } as unknown as BoardPage;
}
const col = (values: number[]) => ({ freq: "D", dates: values.map((_, i) => `2026-01-0${i + 1}`), values });

test("几个分页拼成一个结构，各页的宏观表互不覆盖", () => {
  const macro = (name: string, id: string) => ({ macro: [{ name, series: [{ id, label: id, mode: "values" }] }] });
  const d = mergeLegacy([
    page("overview", { "anchor.close": col([1, 2]), a: col([3]) }, macro("A股风险指数", "a")),
    page("style", { b: col([4]) }, macro("A股风格", "b")),
    page("chips", {}, { chips: { asof: "x" }, system: { head: "h" }, journal: [1] }),
  ]);
  expect(d.macro[0].name).toBe("A股风险指数");
  expect(d.macro[1].name).toBe("A股风格");
  expect(d.anchor.close).toEqual([1, 2]);
  expect([d.system.head, d.chips.asof, d.journal]).toEqual(["h", "x", [1]]);
});
