// 界面偏好（色系、深浅色、侧栏折叠）存浏览器本地；工作相关的状态一律存工作区（技术设计第 9 节）。
import { create } from "zustand";
import { persist } from "zustand/middleware";

export type ThemePref = "system" | "light" | "dark";
export type Palette = "green" | "blue";

export const PALETTE_LABEL: Record<Palette, string> = { green: "学术墨绿", blue: "机构蓝" };

interface UiState {
  theme: ThemePref;
  pal: Palette;
  collapsed: boolean;
  wizardOpen: boolean;
  toggleTheme: (systemDark: boolean) => void;
  togglePal: () => void;
  toggleCollapsed: () => void;
  setWizardOpen: (open: boolean) => void;
}

export function resolveTheme(pref: ThemePref, systemDark: boolean): "light" | "dark" {
  if (pref === "system") return systemDark ? "dark" : "light";
  return pref;
}

/** 切换按钮：以当前实际显示的深浅色为准取反，之后固定，不再跟随系统。 */
export function nextTheme(pref: ThemePref, systemDark: boolean): ThemePref {
  return resolveTheme(pref, systemDark) === "dark" ? "light" : "dark";
}

export const useUi = create<UiState>()(
  persist(
    (set) => ({
      theme: "system",
      pal: "green",
      collapsed: false,
      wizardOpen: false,
      toggleTheme: (systemDark) => set((s) => ({ theme: nextTheme(s.theme, systemDark) })),
      togglePal: () => set((s) => ({ pal: s.pal === "green" ? "blue" : "green" })),
      toggleCollapsed: () => set((s) => ({ collapsed: !s.collapsed })),
      setWizardOpen: (open) => set({ wizardOpen: open }),
    }),
    {
      name: "ywb_ui",
      version: 1,
      // v0 的“长江红”已换成学术墨绿
      migrate: (state) => {
        const s = (state ?? {}) as Partial<UiState> & { pal?: string };
        return { ...s, pal: s.pal === "blue" ? "blue" : "green" } as UiState;
      },
      partialize: (s) => ({ theme: s.theme, pal: s.pal, collapsed: s.collapsed }),
    },
  ),
);
