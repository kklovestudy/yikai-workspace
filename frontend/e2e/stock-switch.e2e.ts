// 快速换股时，任何时刻都不能把一家公司的数字显示在另一家公司名下。
// 接口返回被改成每家公司各不相同的记号数字，并故意让换过去的那一家慢回来；
// 页面里装一个 MutationObserver，记下过程中出现过的每一次“代码是甲、数字是乙”。
import { expect, test, type Page, type Route } from "@playwright/test";

const A = "000333.SZ";
const B = "601398.SH";
/** 每家公司一套记号：PB、合理 PB、收盘价、评级、目标价，别家不会出现 */
const MARK: Record<string, { pb: number; fair: number; close: number; rating: string; target: string; name: string }> = {
  [A]: { pb: 11.11, fair: 33.33, close: 55.55, rating: "甲档评级", target: "777.7", name: "美的集团" },
  [B]: { pb: 22.22, fair: 44.44, close: 66.66, rating: "乙档评级", target: "888.8", name: "工商银行" },
};
const texts = (code: string) => {
  const m = MARK[code];
  return [String(m.pb), String(m.fair), String(m.close), m.rating, m.target, m.name];
};

const win = (pb: number) => ({
  freq: "M", points: 24, start: "2025-01-31", end: "2026-12-09", current: pb, percentile: 0.5, min: pb, max: pb, median: pb,
});

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

async function patch(route: Route, change: (j: any) => void) { // eslint-disable-line @typescript-eslint/no-explicit-any
  const res = await route.fetch();
  const j = await res.json();
  change(j);
  await route.fulfill({ response: res, json: j });
}

/** slow：这家公司的接口晚 1 秒返回。 */
async function mark(page: Page, slow?: string) {
  const wait = async (code: string) => {
    if (code === slow) await new Promise((r) => setTimeout(r, 1000));
  };
  // 样本库里只有一家有研究档案，借它的结构给这两家各造一份
  await page.route(/\/api\/kb\/company\/[^/?]+/, async (route) => {
    const code = decodeURIComponent(route.request().url().split("/company/")[1]);
    const m = MARK[code];
    if (!m) return route.continue();
    await wait(code);
    const res = await route.fetch({ url: route.request().url().replace(/company\/.*/, "company/600519.SH") });
    const j = await res.json();
    j.code = code;
    for (const p of j.profiles) Object.assign(p, { code, company: m.name, rating: m.rating, rating_raw: m.rating, target_raw: m.target, target_mid: Number(m.target) });
    j.timeline = [];
    await route.fulfill({ response: res, json: j });
  });
  await page.route(/\/api\/stocks\/[^/?]+(\/quote|\/valuation)?(\?.*)?$/, async (route) => {
    const [, raw, sub] = /\/api\/stocks\/([^/?]+)(\/quote|\/valuation)?/.exec(route.request().url())!;
    const code = decodeURIComponent(raw);
    const m = MARK[code];
    if (!m) return route.continue();
    await wait(code);
    if (sub === "/valuation") {
      return route.fulfill({
        json: {
          ok: true, code, freq: "M", source: "测试样本", current_date: "2026-12-09",
          series: [["2025-01-31", m.pb], ["2026-12-09", m.pb]], windows: { "5y": win(m.pb), all: win(m.pb) },
        },
      });
    }
    if (sub === "/quote") {
      return patch(route, (j) => {
        j.last = { date: "2026-12-09", close: m.close, change: 0.01, source: "eastmoney" };
        j.bars = [["2026-12-08", m.close, m.close, m.close, m.close], ["2026-12-09", m.close, m.close, m.close, m.close]];
      });
    }
    return patch(route, (j) => {
      j.live = null;
      j.main.PB = m.pb;
    });
  });
}

/** 盯住 root：只要里面的代码是 codes 里的一只，却出现了另一只的记号，就记下来。 */
async function watchMix(page: Page, root: string, codeAt: string) {
  await page.evaluate(
    ({ root, codeAt, table }) => {
      const bad: string[] = [];
      (window as unknown as { __bad: string[] }).__bad = bad;
      const check = () => {
        const box = document.querySelector(root);
        const head = box?.querySelector(codeAt)?.textContent ?? "";
        const body = box?.textContent ?? "";
        for (const [code, others] of table) {
          if (!head.includes(code)) continue;
          for (const t of others) if (body.includes(t)) bad.push(`${code} 名下出现了 ${t}`);
        }
      };
      new MutationObserver(check).observe(document.body, { subtree: true, childList: true, characterData: true });
      check();
    },
    { root, codeAt, table: [[A, texts(B)], [B, texts(A)]] as [string, string[]][] },
  );
}
const mixed = (page: Page) => page.evaluate(() => [...new Set((window as unknown as { __bad: string[] }).__bad)]);

test("个股页按 ] [ 换股：别家的数字一刻也不出现", async ({ page }) => {
  await mark(page, B);
  await page.goto("/#/screen?tab=low");
  await page.locator("main.page table.ft a", { hasText: MARK[A].name }).click();
  const bar = page.locator(".stockbar h1");
  await expect(bar).toContainText(A);
  await expect(page.locator("main.page")).toContainText(String(MARK[A].pb));
  await watchMix(page, "main.page", ".stockbar h1");

  await page.keyboard.press("]");
  await expect(bar).toContainText(B);
  await expect(page.locator("main.page")).toContainText(String(MARK[B].pb));
  await page.keyboard.press("[");
  await expect(bar).toContainText(A);
  await page.keyboard.press("]");
  await expect(bar).toContainText(B);

  expect(await mixed(page)).toEqual([]);
});

test("名单预览按 ↑↓ 换股：数字和合理 PB 都跟着表头那一只", async ({ page }) => {
  await mark(page, B);
  // 给名单加一列合理 PB（样本结果表里没有）；低估名单前两只正好是这两家
  await page.route("**/api/fin/low", (route) =>
    patch(route, (j) => {
      const code = j.columns.indexOf("code");
      j.columns.push("合理PB");
      for (const row of j.rows) row.push(MARK[row[code]]?.fair ?? null);
    }));
  await page.goto("/#/screen?tab=low");
  const peek = page.locator("aside.peek");
  await expect(peek).toContainText(String(MARK[A].fair));
  await watchMix(page, "aside.peek", ".ch small");

  await page.keyboard.press("ArrowDown");
  await expect(peek.locator(".ch small").first()).toContainText(B);
  await expect(peek).toContainText(String(MARK[B].pb));
  await page.keyboard.press("ArrowUp");
  await expect(peek.locator(".ch small").first()).toContainText(A);

  expect(await mixed(page)).toEqual([]);
});

test("换股后不带着上一只的出错提示", async ({ page }) => {
  await page.route("**/api/pool/watchlist/**", (r) => r.fulfill({ status: 500, json: { detail: "甲股票的自选出错" } }));
  await page.route("**/api/stocks/*/pull", (r) => r.fulfill({ status: 500, json: { detail: "甲股票的拉取出错" } }));
  await page.goto("/#/screen?tab=low");
  await page.locator("main.page table.ft a", { hasText: MARK[A].name }).click();
  await expect(page.locator(".stockbar h1")).toContainText(A);
  await page.locator(".stockbar").getByRole("button", { name: /自选/ }).click();
  await page.getByRole("button", { name: "临时拉取" }).click();
  await expect(page.getByText("甲股票的自选出错")).toBeVisible();
  await expect(page.getByText("甲股票的拉取出错")).toBeVisible();

  await page.keyboard.press("]");
  await expect(page.locator(".stockbar h1")).toContainText(B);
  await expect(page.getByRole("button", { name: "临时拉取" })).toBeVisible();
  await expect(page.getByText("甲股票的自选出错")).toHaveCount(0);
  await expect(page.getByText("甲股票的拉取出错")).toHaveCount(0);
});

test("换股保留看图的选项（近 3 年、全部历史）", async ({ page }) => {
  await mark(page);
  await page.goto("/#/screen?tab=low");
  await page.locator("main.page table.ft a", { hasText: MARK[A].name }).click();
  await page.getByRole("button", { name: "全部历史" }).click();
  await page.getByRole("button", { name: "近 3 年" }).click();
  await page.keyboard.press("]");
  await expect(page.locator(".stockbar h1")).toContainText(B);
  await expect(page.getByRole("button", { name: "全部历史" })).toHaveClass("on");
  await expect(page.getByRole("button", { name: "近 3 年" })).toHaveClass("on");
});
