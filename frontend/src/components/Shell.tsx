import { lazy, Suspense, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useLive } from "../api/events";
import { useFinMeta } from "../api/fin";
import { useSystemStatus, useTasks } from "../api/hooks";
import { requestExit } from "../lib/exit";
import { navKey } from "../lib/nav";
import { STATUS_TEXT } from "../lib/tasks";
import { usePaintedTheme } from "../lib/chartStyle";
import { usePeek } from "../store/peek";
import { resolveTheme, useUi, type Theme } from "../store/ui";
import { Icons } from "./Icons";
import { SearchModal } from "./SearchModal";

// 快览里有走势图，点开才加载图表库
const Drawer = lazy(() => import("./StockPeek").then((m) => ({ default: m.Drawer })));

const NAV = [
  [
    { key: "home", to: "/", label: "首页" },
    { key: "board", to: "/board", label: "A股看板" },
    { key: "screen", to: "/screen", label: "财务筛选" },
    { key: "quant", to: "/screen?tab=quant", label: "量化策略" },
    { key: "kb", to: "/kb", label: "研究知识库" },
  ],
  [
    { key: "data", to: "/data", label: "数据中心" },
    { key: "tasks", to: "/tasks", label: "任务中心" },
  ],
] as const;

function Nav({ settings, onSettings }: { settings: boolean; onSettings: () => void }) {
  const loc = useLocation();
  const cur = navKey(loc.pathname, loc.search);
  return (
    <nav className="nav" aria-label="主导航">
      {NAV.map((group, i) => [
        i > 0 && <hr key="hr" />,
        ...group.map((n) => (
          <Link key={n.key} to={n.to} title={n.label} aria-label={n.label} className={n.key === cur ? "active" : ""} aria-current={n.key === cur ? "page" : undefined}>
            {Icons[n.key]}<span className="t">{n.label}</span>
          </Link>
        )),
      ])}
      <button className="end" title="设置" aria-label="设置" aria-expanded={settings} onMouseDown={(e) => e.stopPropagation()} onClick={onSettings}>{Icons.settings}<span className="t">设置</span></button>
    </nav>
  );
}

function Seg<T extends string>({ label, value, options, onPick }: { label: string; value: T; options: readonly (readonly [T, string])[]; onPick: (v: T) => void }) {
  return (
    <div role="group" aria-label={label}>
      <h4>{label}</h4>
      <div className="seg">
        {options.map(([v, l]) => <button key={v} className={v === value ? "on" : ""} aria-pressed={v === value} onClick={() => onPick(v)}>{l}</button>)}
      </div>
    </div>
  );
}

function Settings({ onClose }: { onClose: () => void }) {
  const ui = useUi();
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const down = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) onClose(); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("mousedown", down);
    window.addEventListener("keydown", key);
    return () => {
      window.removeEventListener("mousedown", down);
      window.removeEventListener("keydown", key);
    };
  }, [onClose]);
  return (
    <div className="flyout" role="dialog" aria-label="设置" ref={box}>
      <Seg label="配色" value={ui.theme} options={[["dark", "深色"], ["light", "浅色"], ["system", "跟随系统"]]} onPick={ui.setTheme} />
      <Seg label="表格密度" value={ui.density} options={[["dense", "紧凑"], ["cozy", "舒适"]]} onPick={ui.setDensity} />
      <button onClick={() => { onClose(); ui.setWizardOpen(true); }}>重新走一遍启动向导</button>
    </div>
  );
}

/** 底部状态栏：连接、正在运行的任务、各类数据的日期、工作区和版本。 */
function StatusBar() {
  const { data: status } = useSystemStatus();
  const { data: tasks } = useTasks();
  const live = useLive((s) => s.connected);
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
      <span className="live" title={live ? "任务进度和数据变化会实时显示" : "页面和后台断开了，正在重连"}><span className={`dot ${live ? "ok" : "w"}`} />{live ? "已连接" : "正在重连"}</span>
      {run ? (
        <Link className="run" to="/tasks">
          <span>{run.label}：{STATUS_TEXT[run.status][1]}{run.status === "running" ? ` ${Math.round(run.progress)}%` : ""}</span>
          {run.status === "running" && <span className="bar"><i style={{ width: `${run.progress}%` }} /></span>}
        </Link>
      ) : <span>没有正在运行的任务</span>}
      {m && dates.map(([k, v]) => <span key={k} className="date">{k} <b>{v ?? "-"}</b></span>)}
      <span className="gap" />
      <span className="date">工作区 {status?.workspace?.name ?? "未选择"}</span>
      {status?.dev && <span className="pill a">开发模式</span>}
      <span title={`127.0.0.1:${status?.port ?? "…"}`}>版本 {status?.version ?? "…"}</span>
    </footer>
  );
}

const LIGHT = "(prefers-color-scheme: light)";
function useSystemLight(): boolean {
  const [light, setLight] = useState(() => matchMedia(LIGHT).matches);
  useEffect(() => {
    const m = matchMedia(LIGHT);
    const on = () => setLight(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return light;
}

/** 首帧由 index.html 里的脚本设置，之后切换走这里；theme-color 让窗口标题栏跟着变色。 */
function applyTheme(theme: Theme) {
  document.documentElement.dataset.theme = theme;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", theme === "dark" ? "#111317" : "#f3f5f8");
}

export function Shell({ children }: { children: ReactNode }) {
  const { theme: pref, density, rail, setTheme, setDensity, toggleRail } = useUi();
  const theme = resolveTheme(pref, useSystemLight());
  const [confirmExit, setConfirmExit] = useState(false);
  const [exited, setExited] = useState(false);
  const [exiting, setExiting] = useState(false);
  const [exitError, setExitError] = useState<string | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);
  const [settings, setSettings] = useState(false);
  const drawer = usePeek((s) => s.drawer);
  const main = useRef<HTMLElement>(null);
  const loc = useLocation();

  // 先换页面配色，再通知画图的组件按新颜色重画。页面不重挂，没保存的输入和缩放都留着
  useLayoutEffect(() => {
    applyTheme(theme);
    usePaintedTheme.setState({ theme });
  }, [theme]);
  useLayoutEffect(() => {
    document.documentElement.dataset.density = density;
  }, [density]);

  // 换页回到顶部；从核心结论点过来的由看板自己滚到对应的图
  useLayoutEffect(() => {
    usePeek.getState().setDrawer(null);
    if (!(loc.state as { panel?: string } | null)?.panel) main.current?.scrollTo(0, 0);
  }, [loc.pathname, loc.state]);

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

  const exit = async () => {
    setExiting(true);
    setExitError(null);
    const error = await requestExit();
    setExiting(false);
    if (error) {
      setExitError(error);
      return;
    }
    setConfirmExit(false);
    setExited(true);
  };
  const closeExit = () => {
    if (exiting) return;
    setExitError(null);
    setConfirmExit(false);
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
  const railTip = rail ? "展开侧栏" : "收起侧栏";
  const densityTip = density === "dense" ? "表格换成舒适行高" : "表格换成紧凑行高";
  return (
    <div className={rail ? "app rail" : "app"}>
      <header className="top">
        <div>
          <button className="icon" onClick={toggleRail} title={railTip} aria-label={railTip}>{Icons.side}</button>
          <div className="brand">{Icons.logo}<span>投研工作台</span></div>
        </div>
        <button className="sbox" onClick={() => setSearchOpen(true)} title="搜索或执行命令（Ctrl K）" aria-label="全局搜索">
          {Icons.search}<span>搜索股票、文档、数据集，输入 &gt; 执行命令</span><kbd>Ctrl K</kbd>
        </button>
        <div>
          <button className="icon" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} title={themeTip} aria-label={themeTip}>{theme === "dark" ? Icons.sun : Icons.moon}</button>
          <button className="icon" onClick={() => setDensity(density === "dense" ? "cozy" : "dense")} title={densityTip} aria-label={densityTip}>{density === "dense" ? Icons.rows : Icons.rowsWide}</button>
          <button className="icon" onClick={() => setConfirmExit(true)} title="退出工作台" aria-label="退出工作台">{Icons.power}</button>
        </div>
      </header>
      <div className="body">
        <Nav settings={settings} onSettings={() => setSettings(!settings)} />
        <main className="page" ref={main}><div className="pagein">{children}</div></main>
      </div>
      <StatusBar />
      {settings && <Settings onClose={() => setSettings(false)} />}
      {drawer && <Suspense fallback={null}><Drawer code={drawer} /></Suspense>}
      {searchOpen && <SearchModal onClose={() => setSearchOpen(false)} />}
      {confirmExit && (
        <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && closeExit()}>
          <div className="modal" role="dialog" aria-label="退出工作台">
            <h2>退出工作台？</h2>
            <p className="muted" style={{ margin: 0 }}>后台服务会停止。复制财务数据库前需要先退出。</p>
            {exitError && <div className="banner err"><span>{exitError}</span></div>}
            <div className="act">
              <button onClick={closeExit} disabled={exiting}>取消</button>
              <button className="pri" onClick={exit} disabled={exiting}>{exiting ? "正在退出…" : "退出"}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
