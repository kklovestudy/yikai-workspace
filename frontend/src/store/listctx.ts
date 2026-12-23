// 从名单（筛选结果、评级表、股票池）进个股页时记住来源列表：个股页显示“返回列表”和上一只 / 下一只（[ ]）。
// 名单页自己的筛选和排序也存这里，返回后原样恢复（PRD 8 交互原则）。只在本次会话内有效，不持久化。
import { create } from "zustand";

export interface ListCtx {
  label: string;
  path: string; // 返回的路由，如 /screen?tab=low
  codes: string[];
}

interface State {
  ctx: ListCtx | null;
  views: Record<string, unknown>;
  setCtx: (c: ListCtx | null) => void;
  saveView: (key: string, v: unknown) => void;
}

export const useListCtx = create<State>((set) => ({
  ctx: null,
  views: {},
  setCtx: (ctx) => set({ ctx }),
  saveView: (key, v) => set((s) => ({ views: { ...s.views, [key]: v } })),
}));

/** 个股页看图的选项（近几年、年度还是单季）：换股时页面内容整块换新，这几项要留着。 */
export function useViewPref<T>(key: string, init: T): [T, (v: T) => void] {
  const v = useListCtx((s) => s.views[key] as T | undefined);
  const save = useListCtx((s) => s.saveView);
  return [v ?? init, (x) => save(key, x)];
}
