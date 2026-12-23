// 侧栏、命令栏和按钮的图标：统一 24 格、1.5 描边
const P = { width: 17, height: 17, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.5, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": true } as const;

export const Icons = {
  logo: <svg {...P} strokeWidth={2}><path d="M3 20h18M5 16l4-5 4 3 6-8" /></svg>,
  home: <svg {...P}><path d="M4 11l8-7 8 7v8a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z" /></svg>,
  board: <svg {...P}><path d="M4 4v16h16M8 15l3.5-4.5 3 2.5L19 7" /></svg>,
  screen: <svg {...P}><path d="M4 5h16l-6.2 7.4V19l-3.6-2v-4.6z" /></svg>,
  quant: <svg {...P}><path d="M5 20V10M12 20V4M19 20v-7" /></svg>,
  kb: <svg {...P}><path d="M12 6.5C10 5 7 4.5 4 5v13c3-.5 6 0 8 1.5 2-1.5 5-2 8-1.5V5c-3-.5-6 0-8 1.5zM12 6.5v13" /></svg>,
  data: <svg {...P}><ellipse cx="12" cy="6" rx="7.5" ry="2.8" /><path d="M4.5 6v12c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8V6M4.5 12c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8" /></svg>,
  tasks: <svg {...P}><path d="M4 6l1.5 1.5L8 5M4 13l1.5 1.5L8 12M12 6.5h8M12 13.5h8M12 20h8M4.5 20h3" /></svg>,
  side: <svg {...P}><rect x="3.5" y="5" width="17" height="14" rx="2" /><path d="M9 5v14" /></svg>,
  sun: <svg {...P}><circle cx="12" cy="12" r="4" /><path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.3 5.3L7 7M17 17l1.7 1.7M18.7 5.3L17 7M7 17l-1.7 1.7" /></svg>,
  moon: <svg {...P}><path d="M20 14A8.5 8.5 0 0 1 10 4a8.5 8.5 0 1 0 10 10z" /></svg>,
  rows: <svg {...P}><path d="M4 6h16M4 10h16M4 14h16M4 18h16" /></svg>,
  rowsWide: <svg {...P}><path d="M4 6h16M4 12h16M4 18h16" /></svg>,
  settings: <svg {...P}><path d="M4 7h9M17 7h3M4 17h3M11 17h9" /><circle cx="15" cy="7" r="2" /><circle cx="9" cy="17" r="2" /></svg>,
  power: <svg {...P}><path d="M12 3v9M6.5 7a8 8 0 1 0 11 0" /></svg>,
  search: <svg {...P}><circle cx="11" cy="11" r="6.5" /><path d="M20 20l-4.2-4.2" /></svg>,
};
