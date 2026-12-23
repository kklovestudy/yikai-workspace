// 一页纸正文渲染（PRD 5“Obsidian 写法”）：只读显示，库里的原始 HTML 一律转义不执行；
// 双链显示为普通文字；本地图片走后端只读代理（限制在库根目录内）；提示框 > [!note] 按引用块显示。
import MarkdownIt from "markdown-it";

const md = new MarkdownIt({ html: false, linkify: false, breaks: false, typographer: false });

// 外链只放行 http(s) 和 obsidian://，其余（javascript: 等）去掉链接只留文字
const okLink = /^(https?:|obsidian:)/i;
md.validateLink = (url: string) => okLink.test(url.trim()) || !/^[a-z][a-z0-9+.-]*:/i.test(url.trim());

const IMG_EXT = /\.(png|jpe?g|gif|webp|svg|bmp)$/i;

export interface MdCtx {
  vault: string; // 逻辑名去掉 obsidian: 前缀
  folder: string; // 笔记所在的公司目录（库内相对路径）
}

/** 解开 %20 这类转义；文件名本身带 %（如“毛利率50%.png”）时原样返回，不让整页出错。 */
function decodePath(s: string): string {
  try {
    return decodeURI(s);
  } catch {
    return s;
  }
}

export function assetUrl(ctx: MdCtx, target: string): string {
  // 相对笔记所在目录；后端找不到时再按文件名到 assets/、images/ 和库根的 assets/ 里找
  const path = `${ctx.folder}/${decodePath(target).replace(/^\.\//, "")}`;
  return `/api/kb/asset?vault=${encodeURIComponent(ctx.vault)}&path=${encodeURIComponent(path)}`;
}

/** Obsidian 专有写法转成普通 Markdown。 */
export function preprocess(src: string, ctx: MdCtx): string {
  return src
    .replace(/!\[\[([^\]|]+?)(?:\|[^\]]*)?\]\]/g, (_m, t: string) =>
      IMG_EXT.test(t.trim()) ? `![${t.trim()}](<${assetUrl(ctx, t.trim())}>)` : `〔附件：${t.trim()}〕`,
    )
    .replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, "$2")
    .replace(/\[\[([^\]]+)\]\]/g, (_m, t: string) => t.replace(/#.*$/, ""))
    .replace(/^(\s*>\s*)\[!(\w+)\][-+]?\s*/gm, "$1**$2** ");
}

const defaultImage = md.renderer.rules.image!;
let current: MdCtx | null = null;
md.renderer.rules.image = (tokens, idx, options, env, self) => {
  const t = tokens[idx];
  const src = t.attrGet("src") || "";
  if (current && !/^(https?:|\/api\/kb\/asset)/i.test(src) && IMG_EXT.test(src)) {
    t.attrSet("src", assetUrl(current, src));
  }
  t.attrSet("loading", "lazy");
  return defaultImage(tokens, idx, options, env, self);
};
// 正文里的链接只保留 http(s) 和 obsidian://。相对链接（含 /api/kb/asset?...svg）会按工作台同源打开，
// 指到库里带脚本的 SVG 就能读到页面令牌，所以去掉链接只留文字。图片 src 不走这里，仍可用相对路径。
const okHref = /^(https?:|obsidian:)/i;
md.renderer.rules.link_open = (tokens, idx, options, _env, self) => {
  const t = tokens[idx];
  if (!okHref.test((t.attrGet("href") || "").trim())) {
    for (let j = idx + 1; j < tokens.length; j++) {
      if (tokens[j].type === "link_close") {
        tokens[j].hidden = true;
        break;
      }
    }
    return "";
  }
  t.attrSet("target", "_blank");
  t.attrSet("rel", "noopener noreferrer");
  return self.renderToken(tokens, idx, options);
};
md.renderer.rules.link_close = (tokens, idx, options, _env, self) =>
  tokens[idx].hidden ? "" : self.renderToken(tokens, idx, options);

export function renderMd(src: string, ctx: MdCtx): string {
  current = ctx;
  try {
    return md.render(preprocess(src || "", ctx));
  } finally {
    current = null;
  }
}
