// 界面偏好（深浅色、密度、侧栏、预览、双栏）存浏览器本地；工作相关的状态一律存工作区（技术设计第 9 节）。
import { create } from "zustand";
import { persist } from "zustand/middleware";

export type Theme = "dark" | "light";
export type ThemePref = Theme | "system";
/** dense 紧凑（行高 28），cozy 舒适（行高 34） */
export type Density = "dense" | "cozy";

interface Prefs {
  theme: ThemePref;
  density: Density;
  /** 侧栏收成只有图标 */
  rail: boolean;
  /** 名单右侧显示选中股票的预览 */
  peek: boolean;
  /** 个股页宽屏时左边数据、右边研究 */
  dual: boolean;
  /** 各名单里隐藏的列：名单 → 列的 key */
  hidden: Record<string, string[]>;
}

interface UiState extends Prefs {
  wizardOpen: boolean;
  setTheme: (t: ThemePref) => void;
  setDensity: (d: Density) => void;
  toggleRail: () => void;
  togglePeek: () => void;
  toggleDual: () => void;
  toggleCol: (view: string, key: string) => void;
  showAllCols: (view: string) => void;
  setWizardOpen: (open: boolean) => void;
}

export const UI_VERSION = 3;
const DEFAULTS: Prefs = { theme: "light", density: "dense", rail: false, peek: true, dual: false, hidden: {} };

/**
 * v3 换成研报风格、默认浅色：v2 存的“深色”是当时的默认值，一并换掉（跟随系统的保留）；更早的版本整份从默认开始。
 * index.html 首帧按同样的规则取色。
 */
export function migrateUi(state: unknown, version: number): Prefs {
  if (version < 2) return DEFAULTS;
  const p = { ...DEFAULTS, ...(state as Partial<Prefs> | undefined) };
  return version < 3 && p.theme === "dark" ? { ...p, theme: "light" } : p;
}

export function resolveTheme(pref: ThemePref, systemLight: boolean): Theme {
  return pref === "system" ? (systemLight ? "light" : "dark") : pref;
}

export function toggleHidden(hidden: Record<string, string[]>, view: string, key: string): Record<string, string[]> {
  const cur = hidden[view] ?? [];
  return { ...hidden, [view]: cur.includes(key) ? cur.filter((k) => k !== key) : [...cur, key] };
}

export const useUi = create<UiState>()(
  persist(
    (set) => ({
      ...DEFAULTS,
      wizardOpen: false,
      setTheme: (theme) => set({ theme }),
      setDensity: (density) => set({ density }),
      toggleRail: () => set((s) => ({ rail: !s.rail })),
      togglePeek: () => set((s) => ({ peek: !s.peek })),
      toggleDual: () => set((s) => ({ dual: !s.dual })),
      toggleCol: (view, key) => set((s) => ({ hidden: toggleHidden(s.hidden, view, key) })),
      showAllCols: (view) => set((s) => ({ hidden: { ...s.hidden, [view]: [] } })),
      setWizardOpen: (open) => set({ wizardOpen: open }),
    }),
    {
      name: "ywb_ui",
      version: UI_VERSION,
      migrate: (state, version) => migrateUi(state, version) as UiState,
      partialize: ({ theme, density, rail, peek, dual, hidden }) => ({ theme, density, rail, peek, dual, hidden }),
    },
  ),
);
