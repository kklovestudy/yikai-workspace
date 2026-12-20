import { Link } from "react-router-dom";
import { useSystemStatus } from "../api/hooks";
import { LevelPill, SourceBadge } from "../components/Status";

export function Home() {
  const { data: s, error } = useSystemStatus();
  if (error) return <div className="banner err">{(error as Error).message}</div>;
  if (!s) return <div className="muted">加载中…</div>;
  return (
    <>
      <div className="ph">
        <div>
          <h1>首页</h1>
          <div className="meta" style={{ marginTop: 6 }}>
            <span>M0 工程骨架：驾驶舱的数据源状态、关键信号和待处理事项在 M1 接入</span>
          </div>
        </div>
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
            <h3>应用可用级别</h3>
          </div>
          <div className="list">
            {s.apps.map((a) => (
              <div key={a.id}>
                <span style={{ width: "9em" }}>{a.label}</span>
                <LevelPill level={a.level} />
                <small>{a.missing.length ? `缺：${a.missing.join("、")}` : ""}</small>
              </div>
            ))}
          </div>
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
