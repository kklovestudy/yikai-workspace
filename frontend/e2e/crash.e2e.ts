// 页面组件出错时：只有这一页显示原因和重试，导航还能用；数据恢复后重试能回来。
import { expect, test } from "@playwright/test";

const BAD = { status: 200, contentType: "application/json", body: '{"columns":null,"rows":null}' };

test("页面出错时显示原因，重试后恢复", async ({ page }) => {
  await page.route("**/api/fin/low*", (r) => r.fulfill(BAD));
  await page.goto("/#/screen?tab=low");
  const crash = page.locator(".crash");
  await expect(crash).toBeVisible();
  await expect(crash).toContainText("财务筛选");
  await expect(crash.locator("code")).not.toBeEmpty();

  // 数据恢复前重试：仍然是兜底，不白屏
  await crash.getByRole("button", { name: "重试" }).click();
  await expect(crash).toBeVisible();

  await page.unroute("**/api/fin/low*");
  await crash.getByRole("button", { name: "重试" }).click();
  await expect(page.locator("main.page table").first()).toBeVisible();
  await expect(crash).toHaveCount(0);
});

test("页面出错后可以从顶部菜单去别的页面", async ({ page }) => {
  await page.route("**/api/fin/low*", (r) => r.fulfill(BAD));
  await page.goto("/#/screen?tab=low");
  await expect(page.locator(".crash")).toBeVisible();
  await page.getByRole("link", { name: "任务中心" }).click();
  await expect(page.getByRole("heading", { name: "任务中心" })).toBeVisible();
  await expect(page.locator(".crash")).toHaveCount(0);
});

test("一张图出错，同页其他图照常", async ({ page }) => {
  await page.route("**/api/board/overview", async (r) => {
    const res = await r.fetch();
    const j = await res.json();
    // 只弄坏第一张图的配置
    const p = j.charts.panels.find((x: { kind?: string; starts?: unknown }) => x.starts);
    p.starts = 1;
    await r.fulfill({ response: res, json: j });
  });
  await page.goto("/#/board/overview");
  await expect(page.locator(".crash")).toHaveCount(1);
  await page.locator("#n3").scrollIntoViewIfNeeded(); // 图滚到附近才画
  await expect(page.locator(".bchart canvas").first()).toBeVisible();
});

test("外壳出错时整页兜底，不白屏", async ({ page }) => {
  await page.route("**/api/system/status", (r) =>
    r.fulfill({ status: 200, contentType: "application/json", body: '{"version":{"a":1},"workspace":{"name":"x"},"sources":[],"apps":[]}' }));
  await page.goto("/");
  await expect(page.locator(".crash")).toContainText("重新加载");
});

test("页面脚本加载不到时提示重新加载，加载后恢复", async ({ page }) => {
  await page.goto("/#/tasks");
  await expect(page.getByRole("heading", { name: "任务中心" })).toBeVisible();
  await page.route("**/assets/Kb-*.js", (r) => r.abort());
  await page.getByRole("link", { name: "研究知识库" }).click();
  const crash = page.locator(".crash");
  await expect(crash).toContainText("程序刚更新过");
  await page.unroute("**/assets/Kb-*.js");
  await crash.getByRole("button", { name: "重新加载" }).click();
  await expect(page.getByRole("heading", { name: "研究知识库" })).toBeVisible();
});

test("首页不加载图表库", async ({ page }) => {
  const js: string[] = [];
  page.on("response", (r) => { if (r.url().endsWith(".js")) js.push(r.url()); });
  await page.goto("/");
  await expect(page.locator(".thermo")).toBeVisible();
  expect(js.filter((u) => /Chart/.test(u))).toEqual([]);
});
