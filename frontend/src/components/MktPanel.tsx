// 数据中心“行情与汇率”：自选池（存工作区）、自动取数开关、每只证券的最新日期和估值、最新汇率。
import { Fragment, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useTaskAction, useTasks } from "../api/hooks";
import { useListCtx } from "../store/listctx";
import { useMktStatus, useSaveMktSettings, type MktSettings } from "../api/mkt";
import { fmt } from "../lib/fin";
import { ALL, byGroup, groupCounts } from "../lib/watch";
import { GroupSelect } from "./Watch";

export function MktPanel() {
  const { data, error } = useMktStatus();
  const save = useSaveMktSettings();
  const run = useTaskAction();
  const setCtx = useListCtx((x) => x.setCtx);
  const tasks = useTasks();
  const [s, setS] = useState<MktSettings | null>(null);
  const [text, setText] = useState("");
  const [group, setGroup] = useState(ALL);
  useEffect(() => {
    if (!data) return;
    // 自选可能刚在个股页加减过：跟上最新设置，正在编辑、还没保存的文字不动
    setText((t) => (!s || t === s.watchlist.join("\n") ? data.settings.watchlist.join("\n") : t));
    setS(data.settings);
  }, [data]); // eslint-disable-line react-hooks/exhaustive-deps
  const running = tasks.data?.runs.some((r) => r.task === "mkt.fetch" && (r.status === "queued" || r.status === "running"));
  if (error) return <div className="card"><h3>行情与汇率</h3><div className="banner err"><span>{(error as Error).message}</span></div></div>;
  if (!data || !s) return <div className="card"><h3>行情与汇率</h3><small className="muted">读取中…</small></div>;
  const q = data.datasets["mkt.daily_quote"], fx = data.fx;
  const failed = q?.failed && !Array.isArray(q.failed) ? Object.keys(q.failed) : [];
  const gaps = Object.entries(q?.gaps ?? {});
  const codes = text.split(/[\s,，、;；]+/).map((x) => x.trim()).filter(Boolean);
  const dirty = codes.join(",") !== s.watchlist.join(",");
  // 保存后只在框里的字没有别的改动时换成整理过的写法：点开关、保存途中又敲了字，都不覆盖
  const submit = (next: MktSettings, saving?: string) => {
    const unchanged = saving ?? s.watchlist.join("\n");
    save.mutate(next, { onSuccess: (r) => { setS(r); setText((t) => (t === unchanged ? r.watchlist.join("\n") : t)); } });
  };
  return (
    <div className="card">
      <div className="ch">
        <h3>行情与汇率</h3>
        <span className="row" style={{ gap: 8 }}>
          <small>{q ? `日线截至 ${q.data_date} · 取数于 ${q.created_at.slice(0, 16).replace("T", " ")}` : "还没有取过数"}</small>
          <button disabled={running || run.isPending} onClick={() => run.mutate({ kind: "run", task: "mkt.fetch" })}>{running ? "取数中…" : "立即取数"}</button>
        </span>
      </div>
      {save.error && <div className="banner err"><span>{(save.error as Error).message}</span></div>}
      {run.error && <div className="banner err"><span>{(run.error as Error).message}</span></div>}
      {failed.length > 0 && <div className="banner warn"><span>上次有 {failed.length} 只取数失败、保留了旧数据：{failed.join("、")}。详情见任务中心日志。</span></div>}
      {gaps.length > 0 && <div className="banner warn"><span>{gaps.length} 只的日线中间缺数、还没补上，下次取数再试：{gaps.map(([c, xs]) => `${c}（${xs.map(([a, b]) => (a === b ? a : `${a}～${b}`)).join("、")}）`).join("；")}</span></div>}
      <div className="grid g2">
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <b>自选池</b>
          <textarea rows={6} value={text} onChange={(e) => setText(e.target.value)} placeholder={"每行一个代码，如\n600887\n2319.HK\nhk00700"} />
          <label className="note"><input type="checkbox" checked={s.include_kb} onChange={(e) => submit({ ...s, include_kb: e.target.checked })} /> 并入研究知识库覆盖池（按待补档位，默认 L1；A+H 两个代码都取）</label>
          <label className="note"><input type="checkbox" checked={s.auto} onChange={(e) => submit({ ...s, auto: e.target.checked })} /> 交易日收盘后自动取数（A 股 15:05、港股 16:15 之后），打开工作台时补跑缺的日子</label>
          <div className="row" style={{ gap: 8 }}>
            <button className="pri" disabled={!dirty || save.isPending} onClick={() => submit({ ...s, watchlist: codes }, text)}>保存自选池</button>
            <small className="muted">新加的证券回补最近 {s.backfill_years} 年日线；代码写法随意，保存时统一成 600887.SH、2319.HK。这是唯一的自选清单；别的程序读工作区里自动生成的 config/pools/股票池.csv。</small>
          </div>
          <div className="seg" aria-label="下表按自选分组筛">
            {groupCounts(data.rows).map(([g, n]) => <button key={g} className={g === group ? "on" : ""} onClick={() => setGroup(g)}>{g} {n}</button>)}
          </div>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <b>汇率（1 外币兑人民币）</b>
          {Object.keys(fx).length === 0 ? <small className="muted">还没有汇率。</small> : (
            <dl className="kv2">
              {Object.values(fx).map((f) => (
                <Fragment key={f.pair}>
                  <dt>{f.pair}</dt>
                  <dd>{f.rate.toFixed(4)} <small className="muted">{f.kind} · {f.date} · {f.source === "chinamoney" ? "外汇交易中心" : "新浪"}</small></dd>
                </Fragment>
              ))}
            </dl>
          )}
          <small className="muted">主源是外汇交易中心人民币汇率中间价；某天没有中间价（内地休市）时用最近一天并显示日期，整段取不到时用新浪即期价兜底并标“即期”。</small>
        </div>
      </div>
      {data.xcheck && (data.xcheck.level === "ok"
        ? <small className="muted">行情源交叉核对 {data.xcheck.date}：{data.xcheck.text}。</small>
        : <div className="banner warn"><span>行情源交叉核对 {data.xcheck.date}：{data.xcheck.text}。以主源为准，请到行情软件里看一眼。</span></div>)}
      <div className="tw" style={{ maxHeight: 320 }}>
        <table className="ft">
          <thead><tr><th className="l nos">代码</th><th className="l nos">来自</th><th className="l nos">自选分组</th><th className="nos">最新日期</th><th className="nos">收盘</th><th className="nos">PE-TTM</th><th className="nos">PB-MRQ</th><th className="l nos">来源</th></tr></thead>
          <tbody>
            {byGroup(data.rows, group).map((r) => (
              <tr key={r.code}>
                <td className="l"><Link to={`/stock/${encodeURIComponent(r.code)}`} onClick={() => setCtx({ label: `数据中心 · ${group}`, path: "/data", codes: byGroup(data.rows, group).map((x) => x.code) })}>{r.code}</Link></td>
                <td className="l">{r.pools.join("、")}</td>
                <td className="l">{r.pools.includes("自选") ? <GroupSelect code={r.code} group={r.group} /> : <span className="muted">-</span>}</td>
                <td>{r.date ?? <span className="pill a">未取到</span>}</td>
                <td>{fmt(r.close, "x")}</td>
                <td>{fmt(r.pe_ttm, "x1")}</td>
                <td>{fmt(r.pb_mrq, "x")}</td>
                <td className="l">{r.source ?? "-"}{r.val_primary === false ? <span className="pill a">估值换源</span> : null}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.rows.length === 0 && <small className="muted">取数范围是空的：在上面加自选股，或先扫描研究知识库。</small>}
    </div>
  );
}
