// 侧栏图标，取自 Demo v2
const P = { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.8, "aria-hidden": true } as const;

export const Icons = {
  home: (
    <svg {...P}><path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z" /></svg>
  ),
  board: (
    <svg {...P}><path d="M3 20h18M5 16l4-5 4 3 6-8" /></svg>
  ),
  screen: (
    <svg {...P}><path d="M3 5h18l-7 8v6l-4-2v-4z" /></svg>
  ),
  kb: (
    <svg {...P}><path d="M4 4h6a3 3 0 0 1 3 3v13a2 2 0 0 0-2-2H4zM20 4h-5a2 2 0 0 0-2 2" /><path d="M20 4v14h-7" /></svg>
  ),
  data: (
    <svg {...P}><ellipse cx="12" cy="5" rx="8" ry="3" /><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3" /></svg>
  ),
  tasks: (
    <svg {...P}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></svg>
  ),
  sidebar: (
    <svg width="18" height="18" {...P}><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16" /></svg>
  ),
  search: (
    <svg width="16" height="16" {...P} strokeWidth={2}><circle cx="11" cy="11" r="7" /><path d="M20 20l-4-4" /></svg>
  ),
};
