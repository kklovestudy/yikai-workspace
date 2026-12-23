// 几处界面缺陷的回归：换配色、自选编辑框、估值分位的区间、名单表、样例弹窗。
import { expect, test, type Page } from "@playwright/test";

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

const canvas = (page: Page, card: string) =>
  page.locator(".card", { has: page.getByRole("heading", { name: card }) }).locator("canvas").first();
/** 画布上画的内容；图是滚到附近才画的 */
async function drawn(page: Page, card: string) {
  const c = canvas(page, card);
  await c.scrollIntoViewIfNeeded();
  await page.waitForTimeout(1200); // 等入场动画画完
  return c.evaluate((el) => (el as HTMLCanvasElement).toDataURL());
}

test("换配色：没保存的自选编辑还在，图按新配色重画", async ({ page }) => {
  await page.goto("/#/data");
  const box = page.locator("textarea");
  await box.fill("600887\n还没保存的一行");
  await page.getByRole("button", { name: /换成(浅|深)色/ }).click();
  await expect(box).toHaveValue("600887\n还没保存的一行");

  await page.goto("/#/stock/600519.SH");
  const before = await drawn(page, "历史估值分位（PB）");
  await page.getByRole("button", { name: /换成(浅|深)色/ }).click();
  await expect.poll(() => drawn(page, "历史估值分位（PB）")).not.toBe(before);
});

test("自选编辑框：点开关不覆盖没保存的文字", async ({ page }) => {
  // 不改服务端的设置：保存请求原样回一份
  await page.route("**/api/mkt/settings", (r) => (r.request().method() === "PUT" ? r.fulfill({ json: r.request().postDataJSON() }) : r.continue()));
  await page.goto("/#/data");
  const box = page.locator("textarea");
  await box.fill("600887\n还没保存的一行");
  const saved = page.waitForResponse((r) => r.url().includes("/api/mkt/settings") && r.request().method() === "PUT");
  await page.getByLabel(/并入研究知识库覆盖池/).click();
  await saved;
  await page.waitForTimeout(300);
  await expect(box).toHaveValue("600887\n还没保存的一行");
});

test("历史估值分位：切到全部历史，图的区间跟着变", async ({ page }) => {
  const series = Array.from({ length: 120 }, (_, i) => [`${2017 + Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, "0")}-28`, 1 + i / 20]);
  const win = (start: string) => ({ freq: "M", points: 24, start, end: "2026-12-28", current: 2, percentile: 0.5, min: 1, max: 7, median: 3 });
  await page.route("**/api/stocks/*/valuation", (r) =>
    r.fulfill({ json: { ok: true, code: "600519.SH", freq: "M", source: "测试样本", series, windows: { "5y": win("2022-01-28"), all: win("2017-01-28") } } }));
  await page.goto("/#/stock/600519.SH");
  const five = await drawn(page, "历史估值分位（PB）");
  await page.getByRole("button", { name: "全部历史" }).click();
  await expect.poll(() => drawn(page, "历史估值分位（PB）")).not.toBe(five);
});

test("名单表：股票名是真链接，点勾选框不换右侧预览", async ({ page }) => {
  await page.goto("/#/screen?tab=low");
  const rows = page.locator("main.page table.ft tbody tr[data-code]");
  const first = await rows.first().getAttribute("data-code");
  await expect(rows.first().getByRole("link")).toHaveAttribute("href", `#/stock/${first}`);
  const selected = page.locator('main.page table.ft tbody tr[aria-selected="true"]');
  await expect(selected).toHaveAttribute("data-code", first!);
  await rows.nth(1).locator("input.pick:not(:disabled)").check();
  await expect(selected).toHaveAttribute("data-code", first!);

  // 搜索停手后才筛选，清空后回到全部
  const total = await rows.count();
  await page.getByLabel("搜索名单").fill(first!);
  await expect(rows).toHaveCount(1);
  await page.getByRole("button", { name: "重置筛选" }).click();
  await expect(rows).toHaveCount(total);
  await expect(page.getByLabel("搜索名单")).toHaveValue("");
});

test("来源与样例弹窗：宽表在弹窗里滚动", async ({ page }) => {
  await page.goto("/#/data");
  await page.locator("details summary").filter({ hasText: "张表" }).first().click();
  await page.getByRole("button", { name: "来源与样例" }).first().click();
  const wrap = page.getByRole("dialog", { name: "来源与样例" }).locator(".tw");
  await expect(wrap).toHaveCSS("overflow-x", "auto");
});

test("个股概览：成对的两个数不再压在占位符上", async ({ page }) => {
  await page.goto("/#/stock/600519.SH");
  const list = page.locator(".card", { has: page.getByRole("heading", { name: "估值 · 叙事 · 兑现" }) }).locator("dl");
  await expect(list.locator("dt").first()).toBeVisible();
  expect(await list.locator("dd").count()).toBe(await list.locator("dt").count());
});
