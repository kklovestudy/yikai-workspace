// 财务筛选的“量化策略”页签：名单、漏斗、参数、说明都来自“计算名单”任务写出的数据集，页面不重算。
// 表格有哪些列由数据集决定，加新策略不用改这里。
import { useMemo } from "react";
import { rowsOf, useFinMeta } from "../api/fin";
import { useKbCoverage } from "../api/kb";
import { useQuantList, useQuantStrategy, type QuantStrategy } from "../api/quant";
import { applyFilter, download, fmt, industries, sortRows, toCsv, type Col } from "../lib/fin";
import { byPool, filledCols, paramText, staleNote, totalWeight } from "../lib/quant";
import { ColumnPicker, useCols } from "./ColumnPicker";
import { FinTable } from "./FinTable";
import { COV_COL, CovCell, DEF, useViewState, withCoverage } from "./ListView";
import { WithPeek } from "./StockPeek";
import { PickBar, usePick } from "./Watch";

export function QuantTab() {
  const [st, set] = useViewState("quant");
  const list = useQuantList();
  const items = list.data?.strategies ?? [];
  const id = items.find((x) => x.id === st.extra2)?.id ?? items[0]?.id;
  const q = useQuantStrategy(id);
  if (list.isLoading) return <div className="card muted">读取中…</div>;
  const error = list.error ?? q.error;
  if (error) return <div className="banner err">{(error as Error).message}</div>;
  if (!id) {
    return (
      <div className="card">
        <h3>还没有计算名单</h3>
        <p className="muted" style={{ margin: 0 }}>
          在数据中心登记“财务数据库”（finance.duckdb），再点右上角“计算名单”。以前在别的电脑上调过仓的，先把原来的工作区整个拷过来，持仓记录在里面。
        </p>
      </div>
    );
  }
  return (
    <>
      <div className="fbar">
        <div className="seg">
          {items.map((x) => <button key={x.id} className={x.id === id ? "on" : ""} onClick={() => set({ ...DEF, extra2: x.id })}>{x.name}</button>)}
        </div>
      </div>
      {q.data ? <Strategy key={id} s={q.data} /> : <div className="card muted">读取中…</div>}
    </>
  );
}

function Strategy({ s }: { s: QuantStrategy }) {
  const [st, set] = useViewState("quant");
  const pick = usePick();
  const covQ = useKbCoverage();
  const stale = staleNote(s.data_date, useFinMeta().data?.meta.数据日期?.行情快照日);
  const cov = covQ.data?.ok ? covQ.data.rows : undefined;
  const all = useMemo(() => withCoverage(rowsOf(s.table), cov), [s, cov]);
  const inds = useMemo(() => industries(all), [all]);
  const rows = useMemo(() => {
    let r = applyFilter(byPool(all, st.extra), st);
    if (st.cov) r = r.filter((x) => !!x._cov === (st.cov === "yes"));
    return sortRows(r, st.sort.key, st.sort.dir);
  }, [all, st]);
  const shown = filledCols(s.columns as Col[], byPool(all, st.extra));
  const cols: Col[] = [...shown.slice(0, 1), ...(cov ? [COV_COL] : []), ...shown.slice(1)];
  const visible = useCols(`quant.${s.id}`, cols);
  const nWatch = byPool(all, "watch").length;
  const label = `财务筛选 · ${s.name}`;
  const n = byPool(all, "").length;
  const dirty = st.q || st.ind || st.cov || st.sort.key;
  const first = s.funnel[0]?.count || 1;
  return (
    <>
      <div className="card">
        <div className="ch"><h3>{s.name}</h3><small>{s.summary}</small></div>
        <div className="meta">
          <span className={`pill ${s.kind === "调仓" ? "t" : "a"}`}>{s.kind === "调仓" ? "调仓名单" : "月度提示，持仓不动"}</span>
          <span>行情 {s.data_date}</span>
          <span>财报 {s.report_period}</span>
          <span>生成于 {s.generated_at.slice(0, 16).replace("T", " ")}</span>
          <span>调仓：{s.rebalance_rule}</span>
          <span>上次调仓 {s.previous_rebalance ?? "无"}</span>
          <span>下次调仓 {s.next_rebalance}</span>
          <span>权重合计 {fmt(totalWeight(byPool(all, "")), "pct")}</span>
          {stale && <span className="pill a">{stale}</span>}
          {s.reminder && <span className="pill a">{s.reminder}</span>}
          {s.warnings.map((w) => <span key={w} className="pill a">{w}</span>)}
        </div>
      </div>
      <WithPeek rows={rows}>
      <div className="card">
        <div className="fbar">
          <div className="seg">
            {[["", `入选 ${n}`], ["cand", `候补 ${byPool(all, "cand").length}`], ...(nWatch ? [["watch", `观察 ${nWatch}`]] : []), ["all", "全部"]].map(([v, l]) => (
              <button key={v} className={st.extra === v ? "on" : ""} onClick={() => set({ extra: v })}>{l}</button>
            ))}
          </div>
          <input type="search" placeholder="代码 / 简称" value={st.q} aria-label="搜索名单" onChange={(e) => set({ q: e.target.value })} />
          <select value={st.ind} aria-label="行业" onChange={(e) => set({ ind: e.target.value })}>
            <option value="">全部行业</option>
            {inds.map((i) => <option key={i}>{i}</option>)}
          </select>
          {cov && (
            <select value={st.cov ?? ""} aria-label="覆盖" onChange={(e) => set({ cov: e.target.value })}>
              <option value="">覆盖不限</option>
              <option value="yes">只看已覆盖（老朋友）</option>
              <option value="no">只看未覆盖（新线索）</option>
            </select>
          )}
          {dirty ? <button className="ghost" onClick={() => set({ ...DEF, extra: st.extra, extra2: st.extra2 })}>重置筛选</button> : null}
          <span className="tools">
          <small>共 {rows.length} 只</small>
          <ColumnPicker view={`quant.${s.id}`} cols={cols} />
          <button title="导出全部列" onClick={() => download(`${label}_${s.data_date}.csv`, toCsv(rows, [{ key: "code", label: "代码", fmt: "text" }, ...cols]))}>导出 CSV</button>
          </span>
        </div>
        <PickBar view="quant" pick={pick} />
        <FinTable main pick={pick} rows={rows} cols={visible} sort={st.sort} onSort={(x) => set({ sort: x })} ctxLabel={label} ctxPath="/screen?tab=quant"
          render={(k, r) => (k === "_cov" ? <CovCell r={r} cov={cov} /> : undefined)} />
      </div>
      <div className="grid g2">
        <div className="card"><Changes s={s} /></div>
        <div className="card">
          <h3>说明</h3>
          <ul className="note" style={{ margin: 0, paddingLeft: 18 }}>
            <li>名单是按规则算出来的，不是买卖建议。</li>
            {s.notes.map((x) => <li key={x}>{x}</li>)}
          </ul>
        </div>
      </div>
      </WithPeek>
      <details className="card fold">
        <summary><b>选股漏斗</b> <small className="muted">{s.funnel.map((f) => f.count).join("，")}</small></summary>
        <div className="funnel long">
          {s.funnel.map((f) => (
            <div key={f.step}><span>{f.step}</span><div className="bar"><i style={{ width: `${Math.max(1, (f.count / first) * 100)}%` }} /></div><b>{f.count}</b></div>
          ))}
        </div>
        <small className="muted">数据来源：{s.sources.join("；")}</small>
      </details>
      <details className="card fold">
        <summary><b>换个参数会怎样</b> <small className="muted">按现在的数据重选，一次只改一个参数</small></summary>
        <div className="tw">
          <table className="ft">
            <thead><tr><th className="nos">参数</th><th className="nos">原值</th><th className="nos">改为</th><th className="nos">入选</th><th className="nos">和原参数相同</th></tr></thead>
            <tbody>
              {s.stability.map((x) => (
                <tr key={`${x.参数}-${x.改为}`}><td>{x.参数}</td><td>{paramText(x.原值)}</td><td>{paramText(x.改为)}</td><td>{x.入选}</td><td>{x.相同}</td></tr>
              ))}
              {!s.stability.length && <tr><td colSpan={5} className="l muted">这个策略没有提供</td></tr>}
            </tbody>
          </table>
        </div>
      </details>
      <details className="card fold">
        <summary><b>全部参数</b> <small className="muted">只读，写在程序里</small></summary>
        <dl className="kv2" style={{ gridTemplateColumns: "minmax(12em, 24em) 1fr" }}>
          {s.params.map((p) => [<dt key={`${p.key}-l`}>{p.label}</dt>, <dd key={p.key}>{paramText(p.value)}</dd>])}
        </dl>
      </details>
    </>
  );
}

function Changes({ s }: { s: QuantStrategy }) {
  const monthly = s.kind === "月度提示";
  if (!monthly && !s.previous_rebalance) return <p className="muted">第一次出名单，以这批股票作为起始持仓。</p>;
  return (
    <>
      <div className="ch">
        <h3>{monthly ? "如果现在调仓会换谁" : "这次换了谁"}</h3>
        <small>{monthly ? `和 ${s.previous_rebalance} 的持仓比；${s.next_rebalance} 才正式调仓` : `和 ${s.previous_rebalance} 的持仓比`}</small>
      </div>
      {s.changes.length ? (
        <div className="tw">
          <table className="ft">
            <thead><tr><th className="nos">动作</th><th className="nos l">股票</th><th className="nos l">原因</th></tr></thead>
            <tbody>
              {s.changes.map((c) => <tr key={c.code}><td>{c.动作}</td><td className="l">{c.name} <small className="muted">{c.code}</small></td><td className="l">{c.原因}</td></tr>)}
            </tbody>
          </table>
        </div>
      ) : <p className="muted">没有变化。</p>}
    </>
  );
}
