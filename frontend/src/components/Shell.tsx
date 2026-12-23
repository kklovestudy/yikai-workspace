import { useEffect, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { api } from "../api/client";
import { useFinMeta } from "../api/fin";
import { useSystemStatus, useTasks } from "../api/hooks";
import { navKey } from "../lib/nav";
import { STATUS_TEXT } from "../lib/tasks";
import { useUi } from "../store/ui";
import { Icons } from "./Icons";
import { SearchModal } from "./SearchModal";

const NAV = [
  { key: "home", to: "/", label: "首页" },
  { key: "board", to: "/board", label: "A股看板" },
  { key: "screen", to: "/screen", label: "财务筛选" },
  { key: "quant", to: "/screen?tab=quant", label: "量化策略" },
  { key: "kb", to: "/kb", label: "研究知识库" },
  { key: "data", to: "/data", label: "数据中心" },
  { key: "tasks", to: "/tasks", label: "任务中心" },
];

function Nav() {
  const loc = useLocation();
  const cur = navKey(loc.pathname, loc.search);
  return (
    <nav className="nav" aria-label="主导航">
      {NAV.map((n) => (
        <Link key={n.key} to={n.to} className={n.key === cur ? "active" : ""} aria-current={n.key === cur ? "page" : undefined}>{n.label}</Link>
      ))}
    </nav>
  );
}

/** 底部状态栏：各类数据的日期、正在运行的任务、工作区和版本。 */
function StatusBar() {
  const { data: status } = useSystemStatus();
  const { data: tasks } = useTasks();
  const m = useFinMeta().data?.meta;
  const run = tasks?.runs.find((r) => r.status === "running") ?? tasks?.runs.find((r) => r.status === "awaiting_confirm" || r.status === "queued");
  const dates: [string, string | null | undefined][] = [
    ["财务行情快照", m?.数据日期?.行情快照日],
    ["一致预期", m?.数据日期?.一致预期日期],
    ["财报", m?.数据日期?.财务最新报告期],
    ["PB-ROE 调仓", m?.["PB-ROE"]?.最近建档调仓日],
  ];
  return (
    <footer className="status">
      {m && dates.map(([k, v]) => <span key={k}>{k} <b>{v ?? "-"}</b></span>)}
      <span className="sp">
        {run ? <Link to="/tasks">{run.label}：{STATUS_TEXT[run.status][1]}{run.status === "running" ? ` ${Math.round(run.progress)}%` : ""}</Link> : "没有正在运行的任务"}
      </span>
      <span>工作区 {status?.workspace?.name ?? "未选择"}</span>
      {status?.dev && <span className="pill a">开发模式</span>}
      <span title={`127.0.0.1:${status?.port ?? "…"}`}>版本 {status?.version ?? "…"}</span>
    </footer>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const { theme, toggleTheme, setWizardOpen } = useUi();
  // 图表按画的时候的配色取色：先换页面配色，再让页面整体重画
  const [painted, setPainted] = useState(theme);
  const [confirmExit, setConfirmExit] = useState(false);
  const [exited, setExited] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);

  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearchOpen(true);
      }
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);

  const switchTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    applyTheme(next);
    toggleTheme();
    setPainted(next);
  };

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

  const themeTip = theme === "dark" ? "换成浅色" : "换成深色";
  return (
    <div className="app">
      <header className="top">
        <div className="brand">{Icons.board}<span>投研工作台</span></div>
        <Nav />
        <button className="sbox" onClick={() => setSearchOpen(true)} title="全局搜索（Ctrl K）" aria-label="全局搜索">
          {Icons.search}<span className="t">搜索股票、数据集、应用</span><kbd>Ctrl K</kbd>
        </button>
        <button className="icon" onClick={switchTheme} title={themeTip} aria-label={themeTip}>{theme === "dark" ? Icons.sun : Icons.moon}</button>
        <button className="icon" onClick={() => setWizardOpen(true)} title="首次启动向导：工作区和数据源" aria-label="首次启动向导">{Icons.settings}</button>
        <button className="icon" onClick={() => setConfirmExit(true)} title="退出工作台" aria-label="退出工作台">{Icons.power}</button>
      </header>
      <main className="page" key={painted}>{children}</main>
      <StatusBar />
      {searchOpen && <SearchModal onClose={() => setSearchOpen(false)} />}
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

/** 首帧由 index.html 里的脚本设置，之后切换走这里；theme-color 让窗口标题栏跟着变色。 */
function applyTheme(theme: "dark" | "light") {
  document.documentElement.dataset.theme = theme;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", theme === "dark" ? "#15191f" : "#ffffff");
}
