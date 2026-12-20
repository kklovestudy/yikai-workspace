import { Link } from "react-router-dom";
import { useBoardIndex } from "../api/board";
import { useSystemStatus } from "../api/hooks";
import { AppLevelList, SourceBadge } from "../components/Status";
import { SummaryCards, Thermo } from "./Board";

/** 首页驾驶舱第一版（M1）：数据源状态、看板关键信号、各应用可用级别。 */
export function Home() {
  const { data: s, error } = useSystemStatus();
  const { data: board } = useBoardIndex();
  if (error) return <div className="banner err">{(error as Error).message}</div>;
  if (!s) return <div className="muted">加载中…</div>;
  const sig = board?.signals;
  const asof = board?.pages[0]?.data_date;
  const boardApp = s.apps.find((a) => a.id === "board");
  return (
    <>
      <div className="ph">
        <div>
          <h1>首页</h1>
          <div className="meta" style={{ marginTop: 6 }}>
            {asof ? <span>看板数据截至 {asof}</span> : <span>看板还没有生成</span>}
            {board?.pages[0]?.created_at && <span>生成于 {board.pages[0].created_at.slice(0, 16).replace("T", " ")}</span>}
          </div>
        </div>
      </div>
      <div className="card">
        <div className="ch">
          <h3>看板关键信号</h3>
          <Link to="/board" style={{ fontSize: 13 }}>A股看板 →</Link>
        </div>
        {sig ? (
          <>
            <Thermo c={sig} />
            <SummaryCards c={sig} link={false} />
          </>
        ) : (
          <p className="muted" style={{ margin: 0 }}>
            {boardApp?.level === "full" ? "还没有生成看板，到 A股看板页点“生成看板”。" : "本机没有登记看板取数表，到数据中心登记后生成看板。"}
          </p>
        )}
      </div>
      <div className="grid g2">
        <div className="card">
          <div className="ch">
            <h3>数据源</h3>
            <Link to="/data" style={{ fontSize: 13 }}>数据中心 →</Link>
          </div>
          <div className="list">
            {s.sources.map((src) => (
              <div key={src.name}>
                <span style={{ width: "9em" }}>{src.label}</span>
                <SourceBadge state={src.state} />
              </div>
            ))}
            {s.sources.length === 0 && <div className="muted">还没有打开工作区</div>}
          </div>
        </div>
        <div className="card">
          <div className="ch">
            <h3>应用在这台电脑上的可用级别</h3>
          </div>
          <AppLevelList apps={s.apps} />
        </div>
        <div className="card">
          <div className="ch">
            <h3>运行信息</h3>
          </div>
          <dl className="kv">
            <dt>版本</dt>
            <dd>{s.version}</dd>
            <dt>工作区</dt>
            <dd>{s.workspace ? `${s.workspace.name}（${s.workspace.path}）` : "未选择"}</dd>
            <dt>本机环境目录</dt>
            <dd>{s.env_dir}</dd>
            <dt>程序目录</dt>
            <dd>{s.program_dir}</dd>
            <dt>地址</dt>
            <dd>http://127.0.0.1:{s.port}/</dd>
          </dl>
        </div>
      </div>
    </>
  );
}
