import { useEffect } from "react";
import { HashRouter, Route, Routes } from "react-router-dom";
import { useEventStream } from "./api/events";
import { useSystemStatus } from "./api/hooks";
import { Shell } from "./components/Shell";
import { Wizard } from "./components/Wizard";
import { Board } from "./pages/Board";
import { DataCenter } from "./pages/DataCenter";
import { Home } from "./pages/Home";
import { Placeholder, StockPage } from "./pages/Placeholder";
import { TaskCenter } from "./pages/TaskCenter";
import { useUi } from "./store/ui";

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
          <Route path="/" element={<Home />} />
          <Route path="/board" element={<Board />} />
          <Route path="/board/:page" element={<Board />} />
          <Route path="/screen" element={<Placeholder title="财务筛选" milestone="M2" appId="screen" note="低估、兑现型、叙事反算、季报跟踪、PB-ROE，读取 wb 导出的 Parquet。" />} />
          <Route path="/kb" element={<Placeholder title="研究知识库" milestone="M3" appId="kb" note="评级表、公司档案、催化剂与验证点、待补清单，扫描 Obsidian 库。" />} />
          <Route path="/data" element={<DataCenter />} />
          <Route path="/tasks" element={<TaskCenter />} />
          <Route path="/stock/:code" element={<StockPage />} />
          <Route path="*" element={<Placeholder title="页面不存在" milestone="—" note="请从左侧导航进入。" />} />
        </Routes>
      </Shell>
      {showWizard && <Wizard />}
    </HashRouter>
  );
}
