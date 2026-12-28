// 图表共用的外观：取主题色、浮卡、网格线、折线下的渐变。只管样子，不碰数据和口径。
import { create } from "zustand";

/** 页面上实际生效的配色，由外壳在换好页面配色后写入。 */
export const usePaintedTheme = create<{ theme: string }>(() => ({
  theme: (typeof document !== "undefined" && document.documentElement.dataset.theme) || "light",
}));

/** 图表颜色是画的时候从页面取的：画图的组件订阅它，配色一换按新颜色重算，页面本身不用重挂。 */
export function useChartTheme(): string {
  return usePaintedTheme((s) => s.theme);
}

export function css(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
}

/** #rrggbb 或缩写的 #rgb 加透明度；认不出的原样返回。 */
export function fade(hex: string, a: number): string {
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(hex);
  if (!m) return hex;
  const h = m[1].length === 3 ? m[1].replace(/./g, "$&$&") : m[1];
  const n = parseInt(h, 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

export function tip() {
  return {
    confine: true, backgroundColor: css("--fly"), borderColor: css("--ctl"), borderWidth: 1, padding: [8, 12],
    textStyle: { color: css("--ink"), fontSize: 12 },
    extraCssText: "border-radius:8px;box-shadow:var(--shadow);font-variant-numeric:tabular-nums;",
  };
}

export function grid() {
  return { lineStyle: { color: css("--line"), type: "dashed" } };
}

export function areaUnder(color: string) {
  return { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: fade(color, 0.18) }, { offset: 1, color: fade(color, 0) }] } };
}
