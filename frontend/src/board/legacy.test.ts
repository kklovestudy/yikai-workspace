import { expect, it } from "vitest";
import type { BoardPage } from "../api/board";
import { toLegacy } from "./legacy";

it("筹码分页的三块计算结果带进图表数据", () => {
  const meta = { chips: { a: 1 }, overseas: { b: 2 }, regime: { c: 3 } };
  const page = { key: "chips", series: {}, tables: {}, charts: { panels: [], meta } } as unknown as BoardPage;
  expect(toLegacy(page)).toMatchObject(meta);
});
