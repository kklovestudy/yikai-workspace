// 只开真正能抓错的规则：未用变量、无效赋值、Hook 用法和依赖。排版风格不管。
import js from "@eslint/js";
import hooks from "eslint-plugin-react-hooks";
import ts from "typescript-eslint";

export default ts.config(
  { ignores: ["dist", "test-results", "playwright-report", "src/api/schema.gen.ts"] },
  js.configs.recommended,
  ts.configs.recommended,
  {
    plugins: { "react-hooks": hooks },
    linterOptions: { reportUnusedDisableDirectives: "error" },
    rules: { "react-hooks/rules-of-hooks": "error", "react-hooks/exhaustive-deps": "warn" },
  },
);
