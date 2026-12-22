import { Suspense, useEffect, type ReactNode } from "react";
import { HashRouter, Route, Routes } from "react-router-dom";
import { useEventStream } from "./api/events";
import { useSystemStatus } from "./api/hooks";
import { PageBoundary } from "./components/ErrorBoundary";
import { Shell } from "./components/Shell";
import { Wizard } from "./components/Wizard";
import { lazyPage } from "./lib/lazyPage";
import { Placeholder } from "./pages/Placeholder";
import { useUi } from "./store/ui";

// 每个页面单独一个脚本文件，打开时才加载；图表库只有画图的页面用到
const Home = lazyPage(() => import("./pages/Home").then((m) => m.Home));
const Board = lazyPage(() => import("./pages/Board").then((m) => m.Board));
const Screen = lazyPage(() => import("./pages/Screen").then((m) => m.Screen));
const Kb = lazyPage(() => import("./pages/Kb").then((m) => m.Kb));
const DataCenter = lazyPage(() => import("./pages/DataCenter").then((m) => m.DataCenter));
const TaskCenter = lazyPage(() => import("./pages/TaskCenter").then((m) => m.TaskCenter));
const Stock = lazyPage(() => import("./pages/Stock").then((m) => m.Stock));

const page = (label: string, el: ReactNode) => (
  <PageBoundary label={label}>
    <Suspense fallback={<div className="muted">加载中…</div>}>{el}</Suspense>
  </PageBoundary>
);

export function App() {
  const { data: status, isLoading, error } = useSystemStatus();
  const wizardOpen = useUi((s) => s.wizardOpen);
  const setWizardOpen = useUi((s) => s.setWizardOpen);
  useEventStream();
  const noWorkspace = !isLoading && !error && !status?.workspace;
  // 没有可用的工作区时进入向导；建好工作区后向导继续留着走完数据源登记
  useEffect(() => {
    if (noWorkspace) setWizardOpen(true);
  }, [noWorkspace, setWizardOpen]);
  const showWizard = wizardOpen || noWorkspace;

  return (
    // hash 路由：后端不需要为前端路由做回退配置（技术设计第 9 节）
    <HashRouter>
      <Shell>
        <Routes>
          <Route path="/" element={page("首页", <Home />)} />
          <Route path="/board" element={page("A股看板", <Board />)} />
          <Route path="/board/:page" element={page("A股看板", <Board />)} />
          <Route path="/screen" element={page("财务筛选", <Screen />)} />
          <Route path="/kb" element={page("研究知识库", <Kb />)} />
          <Route path="/data" element={page("数据中心", <DataCenter />)} />
          <Route path="/tasks" element={page("任务中心", <TaskCenter />)} />
          <Route path="/stock/:code" element={page("个股页", <Stock />)} />
          <Route path="*" element={<Placeholder title="页面不存在" milestone="—" note="请从左侧导航进入。" />} />
        </Routes>
      </Shell>
      {showWizard && <Wizard />}
    </HashRouter>
  );
}
