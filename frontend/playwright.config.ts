import { defineConfig } from "@playwright/test";

// 页面冒烟测试：先 `npm run build`，再 `npm run e2e`。
// 两个后端都用合成样本和临时目录，不联网、不碰本机真实数据（tests/e2e_server.py）。
export const FULL = "http://127.0.0.1:18771";
export const EMPTY = "http://127.0.0.1:18772";

const server = (args: string, url: string) => ({
  command: `uv run --frozen python ../tests/e2e_server.py ${args}`,
  url: `${url}/api/health`,
  timeout: 120_000,
  reuseExistingServer: false,
});

export default defineConfig({
  testDir: "e2e",
  testMatch: "*.e2e.ts",
  forbidOnly: !!process.env.CI,
  fullyParallel: true,
  retries: 0,
  reporter: "list",
  use: { baseURL: FULL, viewport: { width: 1440, height: 900 } },
  webServer: [server("--port 18771", FULL), server("--port 18772 --empty", EMPTY)],
});
