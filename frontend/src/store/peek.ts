// 名单里当前选中、在右侧预览的股票。表格不订阅它（几百行重画会卡），只改选中行的标记，见 FinTable。
import { create } from "zustand";

/** 名单最多显示几行；预览只在显示出来的行里选，免得预览的那只不在表里。 */
export const LIST_LIMIT = 600;

interface PeekState {
  code: string | null;
  select: (code: string) => void;
  /** 从首页、评级表点一行弹出的快览；null 是关着 */
  drawer: string | null;
  setDrawer: (code: string | null) => void;
}

export const usePeek = create<PeekState>((set) => ({
  code: null,
  select: (code) => set({ code }),
  drawer: null,
  setDrawer: (drawer) => set({ drawer }),
}));

/** 实际预览哪一只：选中的还在名单里就用它，否则用名单第一只；空名单返回 null。 */
export function peekCode(codes: string[], selected: string | null): string | null {
  return selected && codes.includes(selected) ? selected : codes[0] ?? null;
}

/** ↑↓ 换一只，到头就停。 */
export function stepCode(codes: string[], selected: string | null, d: 1 | -1): string | null {
  const cur = peekCode(codes, selected);
  if (cur == null) return null;
  return codes[Math.max(0, Math.min(codes.length - 1, codes.indexOf(cur) + d))];
}
