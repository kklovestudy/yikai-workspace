// 顶部菜单和按钮的图标
const P = { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.8, "aria-hidden": true } as const;

export const Icons = {
  board: (
    <svg {...P}><path d="M3 20h18M5 16l4-5 4 3 6-8" /></svg>
  ),
  sun: (
    <svg width="17" height="17" {...P}><circle cx="12" cy="12" r="4" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2" /></svg>
  ),
  moon: (
    <svg width="17" height="17" {...P}><path d="M20 14A8.5 8.5 0 0 1 10 4a8.5 8.5 0 1 0 10 10z" /></svg>
  ),
  settings: (
    <svg width="17" height="17" {...P}><path d="M4 7h9M17 7h3M4 17h3M11 17h9" /><circle cx="15" cy="7" r="2" /><circle cx="9" cy="17" r="2" /></svg>
  ),
  power: (
    <svg width="17" height="17" {...P}><path d="M12 3v9M6.5 7a8 8 0 1 0 11 0" /></svg>
  ),
  search: (
    <svg width="16" height="16" {...P} strokeWidth={2}><circle cx="11" cy="11" r="7" /><path d="M20 20l-4-4" /></svg>
  ),
};
