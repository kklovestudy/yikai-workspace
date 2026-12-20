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

export function assetUrl(ctx: MdCtx, target: string): string {
  // 相对笔记所在目录；后端找不到时再按文件名到 assets/、images/ 和库根的 assets/ 里找
  const path = `${ctx.folder}/${decodeURI(target).replace(/^\.\//, "")}`;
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
md.renderer.rules.link_open = (tokens, idx, options, _env, self) => {
  tokens[idx].attrSet("target", "_blank");
  tokens[idx].attrSet("rel", "noreferrer");
  return self.renderToken(tokens, idx, options);
};

export function renderMd(src: string, ctx: MdCtx): string {
  current = ctx;
  try {
    return md.render(preprocess(src || "", ctx));
  } finally {
    current = null;
  }
}
