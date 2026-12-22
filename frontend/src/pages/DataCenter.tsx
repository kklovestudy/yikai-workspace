// 数据中心：数据源登记、防旧财务库提醒、行情与汇率、数据目录（按“一次导入 / 一次生成”分组回滚，
// 每张表可看来源与样例）、本机运行信息与应用可用级别（从首页移来）。
import { Fragment, useState } from "react";
import { useAcceptDb, useDbGuard } from "../api/home";
import { useDataGroups, useDatasetSample, useGroupRollback, useSystemStatus, type DataGroup } from "../api/hooks";
import type { DatasetInfo } from "../api/types";
import { GatewayPanel } from "../components/GatewayPanel";
import { MktPanel } from "../components/MktPanel";
import { AddObsidianLib, SourceRow } from "../components/SourceRows";
import { AppLevelList } from "../components/Status";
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
      {s.workspace && <DbGuardBanner />}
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
      {s.workspace && <Catalog />}
      <GatewayPanel />
      <div className="grid g2">
        <div className="card">
          <div className="ch"><h3>应用在这台电脑上的可用级别</h3></div>
          <AppLevelList apps={s.apps} />
        </div>
        <details className="card">
          <summary><b>本机运行信息</b> <small className="muted">版本 {s.version}</small></summary>
          <dl className="kv" style={{ marginTop: 10 }}>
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
        </details>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- 防旧财务库
function DbGuardBanner() {
  const { data } = useDbGuard();
  const accept = useAcceptDb();
  if (!data || data.status === "none") return null;
  if (data.status === "older") {
    return (
      <div className="banner err" style={{ flexWrap: "wrap" }}>
        <b>财务数据库可能被旧库覆盖</b>
        <span>{data.message}。如果是有意换回旧库，点右边确认；否则把较新的那份复制回来。</span>
        <span className="sp"><button disabled={accept.isPending} onClick={() => accept.mutate()}>以手上这份为准</button></span>
      </div>
    );
  }
  const c = data.current, r = data.recorded;
  return (
    <div className="meta" style={{ fontSize: 12 }}>
      <span>财务数据库：库内最新报告期 {c?.latest_period ?? "-"}{data.status === "unknown" ? `（${data.message}）` : ""}</span>
      {r && <span>记录于 {r.host} · {r.seen_at?.slice(0, 16).replace("T", " ")}（用来发现旧库覆盖新库）</span>}
    </div>
  );
}

// ---------------------------------------------------------------- 数据目录
function Catalog() {
  const { data, error } = useDataGroups();
  const rollback = useGroupRollback();
  const [asking, setAsking] = useState<string | null>(null);
  const [peek, setPeek] = useState<DatasetInfo | null>(null);
  return (
    <div className="card">
      <div className="ch">
        <h3>数据目录</h3>
        <small>按“一次导入 / 一次生成”分组；回滚整组一起回，避免同一批数据新旧混杂。每组保留最近 3 份</small>
      </div>
      {error && <div className="err-text">{(error as Error).message}</div>}
      {rollback.error && <div className="banner err"><span>{(rollback.error as Error).message}</span></div>}
      {data && data.groups.length === 0 && <div className="muted">还没有数据集。可以在任务中心跑一次演示任务试试。</div>}
      {data?.groups.map((g) => (
        <GroupRow key={g.key} g={g} asking={asking === g.key} busy={rollback.isPending}
          onAsk={() => setAsking(g.key)} onCancel={() => setAsking(null)} onPeek={setPeek}
          onRollback={() => rollback.mutate(g.key, { onSettled: () => setAsking(null) })} />
      ))}
      {data && data.legacy.length > 0 && (
        <p className="note" style={{ margin: 0 }}>
          行情与汇率现在放本机环境目录（每台电脑各自取数，不随工作区复制，两台电脑互拷工作区不会互相覆盖）。
          工作区 snapshots/ 里旧的 {data.legacy.join("、")} 已不再读取，可以删掉。
        </p>
      )}
      {peek && <SampleDialog d={peek} onClose={() => setPeek(null)} />}
    </div>
  );
}

function GroupRow(p: { g: DataGroup; asking: boolean; busy: boolean; onAsk: () => void; onCancel: () => void; onRollback: () => void; onPeek: (d: DatasetInfo) => void }) {
  const { g } = p;
  const last = g.datasets.filter((d) => g.last_ids.includes(d.id));
  const m = last[0]?.manifest;
  const staged = g.datasets.reduce((n, d) => n + d.staged.length, 0);
  const prevTime = last[0] ? (() => {
    const i = last[0].versions.findIndex((v) => v.version === last[0].current);
    return last[0].versions[i + 1]?.created_at;
  })() : undefined;
  return (
    <details className="dgroup" style={{ borderTop: "1px solid var(--line)", padding: "10px 0" }}>
      <summary className="row" style={{ gap: 10, flexWrap: "wrap", alignItems: "center" }}>
        <b style={{ minWidth: "8em" }}>{g.label}</b>
        <span className={`pill ${g.where === "local" ? "b" : "t"}`}>{g.where === "local" ? "本机 · 不随工作区复制" : "工作区 · 随工作区复制"}</span>
        {m ? <small>上次{g.action} {shortTime(m.created_at)}{m.host ? ` · ${m.host}` : ""}{m.data_date ? ` · 数据截至 ${m.data_date}` : ""}</small> : <small className="muted">没有生效的数据</small>}
        {staged > 0 && <span className="pill a">{staged} 份待确认</span>}
        <small className="muted">{g.datasets.length} 张表</small>
        <span style={{ marginLeft: "auto" }} onClick={(e) => e.preventDefault()}>
          {p.asking ? (
            <>
              <button disabled={p.busy} onClick={p.onCancel}>不回滚</button>{" "}
              <button className="warn" disabled={p.busy} onClick={p.onRollback}>确认回滚 {last.length} 张表{prevTime ? `到 ${shortTime(prevTime)} 那次` : ""}</button>
            </>
          ) : (
            <button disabled={!g.can_rollback || p.busy} title={g.can_rollback ? `上次${g.action}写出的 ${last.length} 张表一起指回上一份` : "没有更早的一次可以回滚"} onClick={p.onAsk}>
              回滚上次{g.action}
            </button>
          )}
        </span>
      </summary>
      <table className="tbl" style={{ marginTop: 8 }}>
        <thead><tr><th>表</th><th>说明</th><th>行数</th><th>数据截至</th><th>生成</th><th /></tr></thead>
        <tbody>
          {g.datasets.map((d) => (
            <tr key={d.id}>
              <td><code>{d.id}</code>{g.last_ids.includes(d.id) ? null : <small className="muted"> · 不在上次批次</small>}</td>
              <td><small>{d.manifest?.summary}</small>{d.manifest?.quality === "warning" && <span className="pill a" style={{ marginLeft: 6 }}>带警告确认</span>}</td>
              <td className="num">{d.manifest?.rows ?? ""}</td>
              <td className="num">{d.manifest?.data_date ?? ""}</td>
              <td className="num"><small>{d.manifest ? shortTime(d.manifest.created_at) : ""}</small></td>
              <td style={{ textAlign: "right" }}><button className="ghost" disabled={!d.current} onClick={() => p.onPeek(d)}>来源与样例</button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

function extraText(v: unknown): string {
  if (v == null) return "";
  if (typeof v === "string") return v;
  if (typeof v === "object" && !Array.isArray(v)) {
    const t = Object.entries(v as Record<string, unknown>).map(([k, x]) => `${k}：${typeof x === "object" ? JSON.stringify(x) : String(x)}`).join(" · ");
    return t.length > 300 ? `${t.slice(0, 300)}…` : t;
  }
  const s = JSON.stringify(v);
  return s.length > 300 ? `${s.slice(0, 300)}…` : s;
}

function SampleDialog({ d, onClose }: { d: DatasetInfo; onClose: () => void }) {
  const q = useDatasetSample(d.id);
  const m = d.manifest;
  const extra = Object.entries(m?.extra ?? {}).filter(([k]) => !["columns", "universe", "targets", "label", "table", "source"].includes(k));
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal wide" role="dialog" aria-label="来源与样例">
        <h3 style={{ margin: 0 }}><code>{d.id}</code> 来源与样例</h3>
        {m && (
          <dl className="kv">
            <dt>当前版本</dt><dd>{m.version}{d.switched_at ? `（${shortTime(d.switched_at)} 生效）` : ""}</dd>
            <dt>来源</dt><dd>{extraText(m.extra?.source) || "-"}</dd>
            <dt>由谁生成</dt><dd>{m.task ?? "-"} · 运行 {m.run_id ?? "-"}</dd>
            <dt>在哪台电脑</dt><dd>{m.host || "-"} · {shortTime(m.created_at)}</dd>
            <dt>数据截至</dt><dd>{m.data_date ?? "-"} · {m.rows ?? "-"} 行</dd>
            <dt>摘要</dt><dd>{m.summary}</dd>
            {m.warnings.length > 0 && <><dt>警告</dt><dd>{m.warnings.join("；")}</dd></>}
            {extra.map(([k, v]) => <Fragment key={k}><dt>{k}</dt><dd>{extraText(v)}</dd></Fragment>)}
            <dt>历史版本</dt><dd>{d.versions.map((v) => `${v.version}${v.version === d.current ? "（当前）" : ""}`).join("、")}</dd>
          </dl>
        )}
        {q.error && <div className="banner err"><span>{(q.error as Error).message}</span></div>}
        {q.data && (
          <>
            <small className="muted">文件：{q.data.files.join("、") || "-"}{q.data.file ? ` · 样例取自 ${q.data.file} 前 ${q.data.rows.length} 行（共 ${q.data.total}）` : " · 没有 Parquet 文件，不显示样例"}</small>
            {q.data.columns.length > 0 && (
              <div className="tw fin" style={{ maxHeight: 320 }}>
                <table className="ft">
                  <thead><tr>{q.data.columns.map((c) => <th key={c} className="l nos" title={q.data!.dtypes?.[c]}>{c}</th>)}</tr></thead>
                  <tbody>{q.data.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className="l">{v == null ? "" : String(v)}</td>)}</tr>)}</tbody>
                </table>
              </div>
            )}
          </>
        )}
        <div className="act"><button onClick={onClose}>关闭</button></div>
      </div>
    </div>
  );
}
