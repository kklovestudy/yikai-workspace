// 打开每个主要页面，确认渲染出了内容、没有脚本报错、没有掉进错误兜底。
import { expect, test, type Page } from "@playwright/test";
import { EMPTY, FULL } from "../playwright.config";

/** [路由, 有数据时页面上必须出现的文字] */
const PAGES: [string, string | RegExp][] = [
  ["/", /^(截至 \d\d-\d\d：)?估值/],
  ["/board/overview", /数据截至/],
  ["/board/trend", /数据截至/],
  ["/board/chips", /数据截至/],
  ["/board/style", /数据截至/],
  ["/board/thematic", /数据截至/],
  ["/screen?tab=low", /结果表生成/],
  ["/screen?tab=real", /结果表生成/],
  ["/screen?tab=narrative", /结果表生成/],
  ["/screen?tab=quarterly", /结果表生成/],
  ["/screen?tab=pbroe", /结果表生成/],
  ["/screen?tab=chip", /结果表生成/],
  ["/screen?tab=quant", "PB-ROE 样例"],
  ["/screen?tab=industry", "筹码行业"],
  ["/screen?tab=reports", "还没有报告"],
  ["/screen?tab=exports", "还没有导出过"],
  ["/screen?tab=params", "商业模式"],
  ["/kb?tab=ratings", "甲公司"],
  ["/kb?tab=catalysts", /扫描于/],
  ["/kb?tab=followups", /扫描于/],
  ["/kb?tab=pending", /扫描于/],
  ["/kb?tab=docs", "文档库"],
  ["/data", "数据中心"],
  ["/tasks", "任务中心"],
  ["/stock/600519.SH", "行情与当日估值"],
  ["/stock/600519.SH?tab=fin", "600519.SH"],
  ["/stock/600519.SH?tab=chip", "600519.SH"],
  ["/stock/600519.SH?tab=res", "600519.SH"],
  ["/stock/0700.HK", "0700.HK"],
];

function collectErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  return errors;
}

async function settle(page: Page) {
  // SSE 长连接一直开着，不能等 networkidle；等“读取中 / 加载中”消失
  await expect(page.locator("main.page").getByText(/^(读取中|加载中)…$/)).toHaveCount(0);
}

for (const [path, text] of PAGES) {
  test(`有数据：${path}`, async ({ page }) => {
    const errors = collectErrors(page);
    await page.goto(`${FULL}/#${path}`);
    await expect(page.locator("main.page").getByText(text).first()).toBeVisible();
    await settle(page);
    await expect(page.locator(".crash")).toHaveCount(0);
    await expect(page.locator("main.page .banner.err")).toHaveCount(0);
    expect(errors).toEqual([]);
  });
}

for (const path of ["/", "/board/overview", "/screen", "/screen?tab=quant", "/kb", "/kb?tab=docs", "/data", "/tasks", "/stock/600519.SH"]) {
  test(`空工作区：${path}`, async ({ page }) => {
    const errors = collectErrors(page);
    await page.goto(`${EMPTY}/#${path}`);
    await expect(page.locator("main.page")).not.toBeEmpty();
    await settle(page);
    await expect(page.locator(".crash")).toHaveCount(0);
    expect(errors).toEqual([]);
  });
}

test("量化策略：默认只看入选，切到候补能看到原因，勾选能加自选", async ({ page }) => {
  await page.goto(`${FULL}/#/screen?tab=quant`);
  const table = page.locator("table.ft").filter({ hasText: "负债率" });
  await expect(table.getByText("乙银行")).toBeVisible();
  await expect(table.getByText("丙电器")).toHaveCount(0);
  await expect(page.getByText("如果现在调仓会换谁")).toBeVisible();
  await expect(page.getByText("当前 ROE 7.0%，低于 9%")).toBeVisible();
  await page.getByRole("button", { name: /^候补/ }).click();
  await expect(table.getByText("候补：名次靠后")).toBeVisible();
  await table.getByLabel("选中 丙电器").check();
  await expect(page.getByText("已选 1 只")).toBeVisible();
  await expect(page.getByText("只用当期数据选股。")).toBeVisible();
  await page.getByRole("button", { name: "观察 1" }).click();
  await expect(table.getByText("丁电池")).toBeVisible();
  await expect(table.getByText("电力设备")).toBeVisible();
  await expect(table.getByText("要求ROE维持(年)")).toBeVisible();
  await expect(table.getByText("权重")).toHaveCount(0); // 观察的没有权重，这一列不显示
});

test("看板总结论：监控表四个层次都在，点结论跳到对应页签", async ({ page }) => {
  await page.goto(`${FULL}/#/board/overview`);
  const table = page.locator("#c0 table.c0");
  await expect(table.locator("td.lay")).toHaveCount(4);
  await expect(page.getByRole("button", { name: "打印总结论" })).toBeVisible();
  await table.locator("td.lay").filter({ hasText: "① 仓位" }).click();
  await expect(page).toHaveURL(/board\/trend/);
  await expect(page.locator("#p0")).toBeInViewport();
  await expect(page.locator("#p0 .gauge span.on")).toHaveCount(1);
});

test("看板图表画出来了", async ({ page }) => {
  await page.goto(`${FULL}/#/board/trend`);
  for (const id of ["p1", "n0"]) {
    await page.locator(`#${id}`).scrollIntoViewIfNeeded(); // 图滚到附近才画
    await expect(page.locator(`#${id} canvas`), id).toBeVisible();
  }
});

test("牛熊八段页画出了罗盘和图", async ({ page }) => {
  await page.goto(`${FULL}/#/board/chips`);
  await expect(page.locator("#k0 svg circle")).toHaveCount(8);
  for (const id of ["k1", "k6"]) {
    await page.locator(`#${id}`).scrollIntoViewIfNeeded();
    await expect(page.locator(`#${id} canvas`), id).toBeVisible();
  }
});

test("风格页最前面是当前风格判定，收起的分组点开才画", async ({ page }) => {
  await page.goto(`${FULL}/#/board/style`);
  await expect(page.locator("#f0 .k0head b")).toBeVisible();
  await expect(page.locator("#k3 tbody tr").first()).toBeVisible();
  await expect(page.locator("#k12")).toBeHidden();
  await page.locator("nav.anchors").getByRole("link", { name: "资金性质" }).click();
  await expect(page.locator("#k12 canvas")).toBeVisible();
});

test("核心结论跟着总结论，点一条跳到对应的图", async ({ page }) => {
  await page.goto(`${FULL}/#/board/overview`);
  const box = page.getByRole("region", { name: "核心结论" });
  await expect(box).toBeVisible();
  await box.getByText(/个行业跌破止损线/).click();
  await expect(page).toHaveURL(/board\/style/);
  await expect(page.locator("#m5")).toBeInViewport();
});

test("旧链接还能用：行业轮动和行业专题并进了行业与大类", async ({ page }) => {
  for (const old of ["rotation", "topic"]) {
    await page.goto(`${FULL}/#/board/${old}`);
    await expect(page).toHaveURL(/board\/thematic/);
    await expect(page.locator("#s0")).toBeVisible();
  }
});

test("名单旁的预览：点行和上下键换股票，点名字进个股页", async ({ page }) => {
  await page.goto("/#/screen?tab=low");
  const peek = page.getByRole("complementary", { name: "个股预览" });
  const rows = page.locator("main.page table.ft tbody tr[data-code]");
  await expect(rows.first()).toHaveAttribute("aria-selected", "true");
  const code = (i: number) => rows.nth(i).getAttribute("data-code");
  await expect(peek).toContainText((await code(0))!);

  await rows.nth(1).locator("td").nth(3).click();
  await expect(rows.nth(1)).toHaveAttribute("aria-selected", "true");
  await expect(peek).toContainText((await code(1))!);
  await page.keyboard.press("ArrowDown");
  await expect(peek).toContainText((await code(2))!);
  await expect(page.locator("main.page tr[aria-selected=true]")).toHaveCount(1);

  await peek.getByRole("button", { name: "收起预览" }).click();
  await expect(peek).toHaveCount(0);
  await page.getByRole("button", { name: "显示个股预览" }).click();
  await expect(peek).toBeVisible();

  await rows.nth(1).locator("td").first().locator("a").click();
  await expect(page).toHaveURL(/#\/stock\//);
});

test("首页：大标题是当天结论，四个指标带走势线，点指标跳到看板对应的图", async ({ page }) => {
  await page.goto("/#/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("估值");
  await expect(page.locator(".hero p")).toContainText("综合温度");
  await expect(page.locator(".metric")).toHaveCount(4);
  await expect(page.locator(".metric").getByRole("img", { name: "周线 RSI走势" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "跌破止损线", exact: true })).toBeVisible();
  await page.locator(".metric").filter({ hasText: "股权风险溢价" }).click();
  await expect(page).toHaveURL(/board\/trend/);
  await expect(page.locator("#n0")).toBeInViewport();
});

test("标题字体随程序带：不靠电脑上装的字体，许可证一起发", async ({ page, request }) => {
  await page.goto("/#/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("估值");
  const loaded = await page.evaluate(async () => (await document.fonts.load('900 40px "WB Serif SC"', "估值")).map((f) => f.status));
  expect(loaded).toEqual(["loaded"]);
  await expect(page.getByRole("heading", { level: 1 })).toHaveCSS("font-family", /^"WB Serif SC"/);
  expect(await (await request.get("/fonts/OFL.txt")).text()).toContain("SIL OPEN FONT LICENSE");
});

test("窗口底部不放控件和要紧信息：数据日期和设置都在顶栏", async ({ page }) => {
  await page.goto("/#/");
  const bar = page.locator("header.top");
  await expect(bar.getByRole("button", { name: "设置" })).toBeVisible();
  await bar.getByText("数据日期").click();
  await expect(bar.getByText("一致预期")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(bar.getByText("一致预期")).toBeHidden();
  await expect(page.locator("footer")).toHaveCount(0);
});

test("默认浅色，切换后刷新仍是深色；量化策略在菜单里单独亮", async ({ page }) => {
  await page.goto("/#/screen?tab=quant");
  const html = page.locator("html");
  await expect(html).toHaveAttribute("data-theme", "light");
  const nav = page.getByRole("navigation", { name: "主导航" });
  await expect(nav.locator("[aria-current=page]")).toHaveText("量化策略");
  await page.getByRole("button", { name: "换成深色" }).click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "dark");
});

test("侧栏可以收成图标，收起后链接还有名字，刷新后保持", async ({ page }) => {
  await page.goto("/#/tasks");
  const nav = page.getByRole("navigation", { name: "主导航" });
  const width = () => nav.evaluate((el) => el.getBoundingClientRect().width);
  expect(await width()).toBeGreaterThan(150);
  await page.getByRole("button", { name: "收起侧栏" }).click();
  await expect.poll(width).toBeLessThan(60);
  await page.reload();
  await expect(page.getByRole("button", { name: "展开侧栏" })).toBeVisible();
  await expect(nav.getByRole("link", { name: "数据中心" })).toBeVisible();
});

test("命令棒：选中任务只看说明，不会自己运行；页面命令能跳转", async ({ page }) => {
  const runs: string[] = [];
  page.on("request", (r) => { if (r.method() === "POST") runs.push(r.url()); });
  await page.goto("/#/");
  await expect(page.getByRole("heading", { level: 1, name: /估值/ })).toBeVisible();
  const box = page.getByRole("dialog");
  await page.keyboard.press("Control+k");
  await page.keyboard.type(">行情与汇率");
  await expect(box.getByRole("button", { name: /^运行/ })).toBeVisible();
  await page.keyboard.press("Enter");
  await page.waitForTimeout(300);
  expect(runs).toEqual([]);
  await page.keyboard.press("Control+a");
  await page.keyboard.type(">数据中心");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/#\/data/);
  await expect(box).toHaveCount(0);
});

test("评级表点一行打开快览，Esc 关掉，还在原来的页面", async ({ page }) => {
  await page.goto("/#/kb?tab=ratings");
  await page.locator("tr.go").filter({ hasText: "600519" }).locator("td").nth(2).click();
  const drawer = page.getByLabel("个股快览");
  await expect(drawer).toContainText("600519.SH");
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(page).toHaveURL(/kb\?tab=ratings/);
});

test("个股页：往下滚名字和现价还在；宽窗口能并排看研究", async ({ page }) => {
  await page.goto("/#/stock/600519.SH");
  await expect(page.getByText("行情与当日估值")).toBeVisible();
  await page.getByRole("button", { name: "数据 + 研究" }).click();
  await expect(page.getByText("行情与当日估值")).toBeVisible();
  await expect(page.getByText("资料范围与日期").first()).toBeVisible();
  await page.locator("main.page").hover();
  await page.mouse.wheel(0, 600);
  await expect(page.locator(".stockbar")).toBeInViewport();
  await page.setViewportSize({ width: 1000, height: 900 });
  await expect(page.getByRole("button", { name: /双栏|数据 \+ 研究/ })).toHaveCount(0);
});

test("名单的列可以隐藏，刷新后保持", async ({ page }) => {
  await page.goto("/#/screen?tab=low");
  const head = page.locator("main.page table.ft thead");
  await expect(head).toContainText("申万一级");
  await page.locator(".colpick summary").click();
  await page.locator(".colpick").getByLabel("申万一级").uncheck();
  await expect(head).not.toContainText("申万一级");
  await page.reload();
  await expect(head).toContainText("总市值");
  await expect(head).not.toContainText("申万一级");
});

test("连接 AI 工具：默认不开放，勾选后生效；换工具能复制对应的配置", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/#/data");
  const box = page.getByRole("region", { name: "连接 AI 工具" });
  await expect(box.getByText("没有开放内容")).toBeVisible();
  await box.getByRole("checkbox", { name: "研究笔记" }).click();
  await expect(box.getByText("已开放 1 类内容")).toBeVisible();
  await page.reload();
  await expect(box.getByRole("checkbox", { name: "研究笔记" })).toBeChecked();
  await expect(box.getByRole("checkbox", { name: "公告类文档" })).not.toBeChecked();
  await box.getByRole("checkbox", { name: "研究笔记" }).click();
  await expect(box.getByText("没有开放内容")).toBeVisible();

  const copied = () => page.evaluate(() => navigator.clipboard.readText());
  await box.getByRole("button", { name: "复制配置" }).click();
  await expect(box.getByText("已复制")).toBeVisible();
  expect(await copied()).toContain("[mcp_servers.workbench]");
  await box.getByRole("button", { name: "WorkBuddy" }).click();
  await expect(box.getByText("已复制")).toHaveCount(0);
  await box.getByRole("button", { name: "复制配置" }).click();
  await expect(box.getByText("已复制")).toBeVisible();
  expect(JSON.parse(await copied()).mcpServers.workbench.args).toEqual(["-m", "workbench", "mcp"]);
});
