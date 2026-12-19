import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// 开发：先在仓库根目录运行 `uv run python -m workbench serve --dev --port 18765`，
// 再在这里 `npm run dev`，Vite 把 /api 代理到后端。
export default defineConfig({
  plugins: [react()],
  build: {
    // 统信 UOS v20 自带的旧版 Chromium（技术设计 3.1、10.5）
    target: "chrome87",
    outDir: "dist",
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: "http://127.0.0.1:18765", changeOrigin: false },
    },
  },
  test: {
    environment: "node",
  },
});
