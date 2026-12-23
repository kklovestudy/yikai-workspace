// 构建产物要能在 Chrome 87 上跑（统信自带的浏览器）。构建工具只降级语法、不补运行时方法，
// 依赖库升级时可能悄悄带进新接口，打开页面就报错。先 `npm run build`，再 `node scripts/check-chrome87.mjs`。
/* global console, process */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

/** [写法, Chrome 从哪一版起支持] */
const TOO_NEW = [
  [/\.at\(/, "Array/String.at（92）"],
  [/Object\.hasOwn\b/, "Object.hasOwn（93）"],
  [/\.findLast(Index)?\(/, "findLast（97）"],
  [/\bstructuredClone\(/, "structuredClone（98）"],
  [/crypto\.randomUUID\b/, "crypto.randomUUID（92）"],
  [/AbortSignal\.(timeout|any)\b/, "AbortSignal.timeout / any（103+）"],
  [/\.(toSorted|toReversed|toSpliced)\(/, "toSorted 等（110）"],
  [/(Object|Map)\.groupBy\b/, "groupBy（117）"],
  [/Promise\.withResolvers\b/, "Promise.withResolvers（119）"],
  [/Array\.fromAsync\b/, "Array.fromAsync（121）"],
];

const dir = process.argv[2] ?? "dist/assets";
const files = readdirSync(dir).filter((f) => f.endsWith(".js"));
if (!files.length) {
  console.error(`${dir} 里没有脚本文件，先 npm run build`);
  process.exit(1);
}
let bad = 0;
for (const f of files) {
  const src = readFileSync(join(dir, f), "utf-8");
  for (const [re, name] of TOO_NEW) {
    const hit = re.exec(src);
    if (!hit) continue;
    bad += 1;
    console.error(`${f}: 用了 ${name} → …${src.slice(Math.max(0, hit.index - 60), hit.index + 40)}…`);
  }
}
if (bad) process.exit(1);
console.log(`${files.length} 个脚本文件里没有发现 Chrome 87 不支持的运行时接口`);
