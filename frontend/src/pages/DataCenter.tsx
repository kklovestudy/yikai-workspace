import { useState } from "react";
import { useDatasets, useRollback, useSystemStatus } from "../api/hooks";
import type { DatasetInfo } from "../api/types";
import { MktPanel } from "../components/MktPanel";
import { AddObsidianLib, SourceRow } from "../components/SourceRows";
import { shortTime } from "../lib/tasks";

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
          <small>检查路径在不在、Excel 是否被占用；内容校验随各数据源接入</small>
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
      {s.workspace && <div className="fin"><MktPanel /></div>}
      {s.workspace && <Datasets />}
    </>
  );
}

function Datasets() {
  const { data, error } = useDatasets();
  const rollback = useRollback();
  const [asking, setAsking] = useState<string | null>(null);
  return (
    <div className="card">
      <div className="ch">
        <h3>数据集</h3>
        <small>工作区 snapshots/&lt;数据集&gt;/&lt;版本&gt;/，current.json 指向当前版本，默认保留最近 3 份</small>
      </div>
      {error && <div className="err-text">{(error as Error).message}</div>}
      {rollback.error && <div className="err-text">{(rollback.error as Error).message}</div>}
      {data && data.length === 0 && <div className="muted">还没有数据集。可以在任务中心跑一次演示任务试试。</div>}
      {data && data.length > 0 && (
        <table className="tbl">
          <thead>
            <tr>
              <th>数据集</th>
              <th>当前版本</th>
              <th>行数</th>
              <th>数据截至</th>
              <th>说明</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {data.map((d) => (
              <DatasetRow
                key={d.id}
                d={d}
                asking={asking === d.id}
                busy={rollback.isPending}
                onAsk={() => setAsking(d.id)}
                onCancel={() => setAsking(null)}
                onRollback={() => rollback.mutate(d.id, { onSettled: () => setAsking(null) })}
              />
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function DatasetRow(p: {
  d: DatasetInfo;
  asking: boolean;
  busy: boolean;
  onAsk: () => void;
  onCancel: () => void;
  onRollback: () => void;
}) {
  const { d } = p;
  // 后端按版本先后排好（新的在前），当前版本的下一项就是“上一份”
  const i = d.versions.findIndex((v) => v.version === d.current);
  const prev = i >= 0 ? d.versions[i + 1] : undefined;
  return (
    <tr>
      <td>
        <code>{d.id}</code>
      </td>
      <td className="num">
        {d.current ?? <span className="muted">无</span>}
        {d.switched_at && <small> · {shortTime(d.switched_at)} 切换</small>}
        {d.staged.length > 0 && <span className="pill a" style={{ marginLeft: 6 }}>{d.staged.length} 份待确认</span>}
      </td>
      <td className="num">{d.manifest?.rows ?? ""}</td>
      <td className="num">{d.manifest?.data_date ?? ""}</td>
      <td>
        <small>{d.manifest?.summary}</small>
        {d.manifest?.quality === "warning" && <span className="pill a" style={{ marginLeft: 6 }}>带警告确认</span>}
      </td>
      <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
        {p.asking ? (
          <>
            <button disabled={p.busy} onClick={p.onCancel}>不回滚</button>{" "}
            <button className="warn" disabled={p.busy} onClick={p.onRollback}>
              回滚到 {prev?.version}
            </button>
          </>
        ) : (
          <button disabled={!d.can_rollback || p.busy} title={d.can_rollback ? undefined : "没有更早的版本"} onClick={p.onAsk}>
            回滚上一份
          </button>
        )}
      </td>
    </tr>
  );
}
