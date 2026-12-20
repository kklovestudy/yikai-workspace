import { useEffect, useState, type ReactNode } from "react";
import { NavLink } from "react-router-dom";
import { api } from "../api/client";
import { useSystemStatus } from "../api/hooks";
import { PALETTE_LABEL, resolveTheme, useUi } from "../store/ui";
import { Icons } from "./Icons";

const NAV = [
  { to: "/", label: "首页", icon: Icons.home, end: true },
  { to: "/board", label: "A股看板", icon: Icons.board },
  { to: "/screen", label: "财务筛选", icon: Icons.screen },
  { to: "/kb", label: "研究知识库", icon: Icons.kb },
  { to: "/data", label: "数据中心", icon: Icons.data },
  { to: "/tasks", label: "任务中心", icon: Icons.tasks },
];

function useSystemDark(): boolean {
  const mq = "(prefers-color-scheme: dark)";
  const [dark, setDark] = useState(() => matchMedia(mq).matches);
  useEffect(() => {
    const m = matchMedia(mq);
    const on = () => setDark(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return dark;
}

export function Shell({ children }: { children: ReactNode }) {
  const { theme, pal, collapsed, toggleTheme, togglePal, toggleCollapsed, setWizardOpen } = useUi();
  const systemDark = useSystemDark();
  const resolved = resolveTheme(theme, systemDark);
  const { data: status } = useSystemStatus();
  const [confirmExit, setConfirmExit] = useState(false);
  const [exited, setExited] = useState(false);

  useEffect(() => {
    const root = document.documentElement;
    root.dataset.theme = resolved;
    root.dataset.pal = pal;
    document.body.classList.toggle("collapsed", collapsed);
  }, [resolved, pal, collapsed]);

  const exit = async () => {
    try {
      await api.post("/api/system/shutdown");
    } finally {
      setConfirmExit(false);
      setExited(true);
    }
  };

  if (exited) {
    return (
      <div className="wz">
        <div className="in card">
          <h2>工作台已退出</h2>
          <p className="muted">可以关闭这个窗口了。下次双击 start.bat 重新打开。</p>
        </div>
      </div>
    );
  }

  return (
    <div className="app">
      <aside className="side">
        <div className="brand">
          个人投研工作台
          <small>工作区：{status?.workspace?.name ?? "未选择"}</small>
        </div>
        <nav className="nav">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end}>
              {n.icon}
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="foot">
          <button className="linkbtn" onClick={() => setWizardOpen(true)}>首次启动向导</button>
          <button className="linkbtn" onClick={() => toggleTheme(systemDark)}>
            切换{resolved === "dark" ? "浅色" : "深色"}
          </button>
          <button className="linkbtn" onClick={togglePal}>
            色系：{PALETTE_LABEL[pal]} → {PALETTE_LABEL[pal === "green" ? "blue" : "green"]}
          </button>
          <span>版本 {status?.version ?? "…"}</span>
        </div>
      </aside>
      <div className="main">
        <header className="top">
          <button className="ghost" onClick={toggleCollapsed} aria-label="收起或展开侧边栏" title="收起/展开侧边栏" style={{ padding: "6px 8px" }}>
            {Icons.sidebar}
          </button>
          <div className="sbox" title="全局搜索在 M2 接入">
            {Icons.search}搜索股票、文档、数据集、应用（M2 接入）<kbd>Ctrl K</kbd>
          </div>
          <div className="env">
            {status?.dev && <span className="pill a" style={{ marginRight: 6 }}>开发模式</span>}
            127.0.0.1:{status?.port ?? "…"}
          </div>
          <button onClick={() => setConfirmExit(true)}>退出工作台</button>
        </header>
        <main className="page">{children}</main>
      </div>
      {confirmExit && (
        <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && setConfirmExit(false)}>
          <div className="modal" role="dialog" aria-label="退出工作台">
            <h2>退出工作台？</h2>
            <p className="muted" style={{ margin: 0 }}>后台服务会停止。复制财务数据库前需要先退出。</p>
            <div className="act">
              <button onClick={() => setConfirmExit(false)}>取消</button>
              <button className="pri" onClick={exit}>退出</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
