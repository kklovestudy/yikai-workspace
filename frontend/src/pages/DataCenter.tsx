import { useSystemStatus } from "../api/hooks";
import { AddObsidianLib, SourceRow } from "../components/SourceRows";

export function DataCenter() {
  const { data: s } = useSystemStatus();
  if (!s) return <div className="muted">加载中…</div>;
  return (
    <>
      <div className="ph">
        <div>
          <h1>数据中心</h1>
          <div className="meta" style={{ marginTop: 6 }}>
            <span>工作区只记数据源的逻辑名，这里登记的是本机路径，写在 {s.env_dir} 的 env.yaml</span>
          </div>
        </div>
      </div>
      <div className="card">
        <div className="ch">
          <h3>数据源登记</h3>
          <small>M0 只检查路径在不在；占用检测和内容校验随各数据源接入</small>
        </div>
        {s.workspace ? (
          <div>
            {s.sources.map((src) => (
              <SourceRow key={src.name} s={src} />
            ))}
            <AddObsidianLib />
          </div>
        ) : (
          <div className="muted">请先在首次启动向导里选择工作区。</div>
        )}
      </div>
    </>
  );
}
