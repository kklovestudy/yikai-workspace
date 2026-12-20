// 路径小工具：同时认 Windows（D:\a\b、\\server\share）和 POSIX（/a/b）写法。

const DRIVE_ROOT = /^[A-Za-z]:[\\/]?$/;

/** 上一级目录；到盘符根（D:\）或 / 为止，再往上返回 null（即盘符列表）。 */
export function parentOf(p: string | null | undefined): string | null {
  if (!p) return null;
  const s = p.trim();
  if (!s || DRIVE_ROOT.test(s) || s === "/") return null;
  const trimmed = s.replace(/[\\/]+$/, "");
  const idx = Math.max(trimmed.lastIndexOf("\\"), trimmed.lastIndexOf("/"));
  if (idx < 0) return null;
  const head = trimmed.slice(0, idx);
  if (/^[A-Za-z]:$/.test(head)) return head + "\\"; // D:\a → D:\（不是 D:）
  if (head === "") return "/";
  if (/^\\\\[^\\]+$/.test(head)) return null; // \\server\share 的上一级没法列
  return head;
}

/** 从自身开始逐级往上的候选目录，用于打开弹窗时找到第一个还存在的位置。 */
export function ancestors(p: string): string[] {
  const out: string[] = [];
  let cur: string | null = p;
  while (cur && out.length < 64) {
    out.push(cur);
    cur = parentOf(cur);
  }
  return out;
}

export function baseName(p: string): string {
  return p.replace(/[\\/]+$/, "").split(/[\\/]/).pop() ?? "";
}
