// 界面偏好（深浅色、名单旁的预览）存浏览器本地；工作相关的状态一律存工作区（技术设计第 9 节）。
import { create } from "zustand";
import { persist } from "zustand/middleware";

export type Theme = "dark" | "light";

interface UiState {
  theme: Theme;
  /** 名单右侧显示选中股票的预览 */
  peek: boolean;
  wizardOpen: boolean;
  toggleTheme: () => void;
  togglePeek: () => void;
  setWizardOpen: (open: boolean) => void;
}

export const UI_VERSION = 2;

/** v2 换成深色终端：以前存的色系和深浅色不沿用，统一从深色开始。index.html 首帧按同样的规则取色。 */
export function migrateUi(state: unknown, version: number): Pick<UiState, "theme" | "peek"> {
  const s = (version >= 2 ? state ?? {} : {}) as Partial<UiState>;
  return { theme: s.theme === "light" ? "light" : "dark", peek: s.peek !== false };
}

export const useUi = create<UiState>()(
  persist(
    (set) => ({
      theme: "dark",
      peek: true,
      wizardOpen: false,
      toggleTheme: () => set((s) => ({ theme: s.theme === "dark" ? "light" : "dark" })),
      togglePeek: () => set((s) => ({ peek: !s.peek })),
      setWizardOpen: (open) => set({ wizardOpen: open }),
    }),
    {
      name: "ywb_ui",
      version: UI_VERSION,
      migrate: (state, version) => migrateUi(state, version) as UiState,
      partialize: (s) => ({ theme: s.theme, peek: s.peek }),
    },
  ),
);
