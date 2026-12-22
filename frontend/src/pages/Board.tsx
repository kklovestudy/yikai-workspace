/* eslint-disable @typescript-eslint/no-explicit-any */
// A股看板：4 个分页（总览与大势、行业轮动、风格与大类、行业专题），图表口径与旧看板 A股看板.html 一致。
import { useMemo, useRef, useState, type ReactNode } from "react";
import { Link, Navigate, useParams } from "react-router-dom";
import { useBoardIndex, useBoardPage, type BoardPage, type PageKey, type Panel, type Signals } from "../api/board";
import { ApiError } from "../api/client";
import { useSystemStatus, useTaskAction, useTasks } from "../api/hooks";
import { Chart, type ChartHandle } from "../board/Chart";
import { buildOption, esc, f2, f2s, hogLead, lastNotNull, setSkin, type PanelState } from "../board/charts";
import { toLegacy, type Legacy } from "../board/legacy";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { DegradeBanner } from "../components/Status";
import { resolveTheme, useUi } from "../store/ui";

const TABS: { key: PageKey; label: string }[] = [
  { key: "overview", label: "总览与大势" },
  { key: "rotation", label: "行业轮动" },
  { key: "style", label: "风格与大类" },
  { key: "topic", label: "行业专题" },
];
const START_LABEL: Record<string, string> = { all: "全部", "10y": "10年", "5y": "5年", "3y": "3年", "1y": "1年", "6m": "近半年", "3m": "近3月", "1m": "近1月", "1w": "近1周" };
const HEIGHT: Record<string, number> = { normal: 340, tall: 440, xltall: 520, sector: 380 };

function Tag({ k, children }: { k: string; children: ReactNode }) {
  return <span className={`btag ${k}`}>{children}</span>;
}

// ---------------------------------------------------------------- 生成按钮与状态条
function useBuild() {
  const { data: tasks } = useTasks();
  const action = useTaskAction();
  const t = tasks?.types.find((x) => x.type === "board.build");
  const run = t?.active_run ? tasks?.runs.find((r) => r.id === t.active_run) : undefined;
  return { t, run, action };
}

function BuildButton({ label = "生成看板" }: { label?: string }) {
  const { t, run, action } = useBuild();
  const busy = !!run && (run.status === "queued" || run.status === "running");
  const reason = t?.disabled_reason ?? (run ? "上一次生成还没结束" : null);
  return (
    <span className="row">
      <button className="pri" disabled={!t || !!reason || action.isPending} title={reason ?? "读取看板取数表，按 engine.py 口径重算 4 个分页"}
        onClick={() => action.mutate({ kind: "run", task: "board.build" })}>
        {busy ? `生成中 ${Math.round(run!.progress)}%` : label}
      </button>
      {run?.status === "awaiting_confirm" && <Link to="/tasks">有警告等待确认 →</Link>}
      {action.error && <span className="err-text">{(action.error as Error).message}</span>}
    </span>
  );
}

function LastRunNote() {
  const { data: tasks } = useTasks();
  const last = tasks?.runs.find((r) => r.task === "board.build");
  if (!last || last.status !== "failed") return null;
  return (
    <div className="banner err">
      <b>上次生成没有完成</b>
      <span>{last.message}{last.details.length ? `：${last.details.slice(0, 2).join("；")}${last.details.length > 2 ? " 等" : ""}` : ""}。当前看板仍是上一份。</span>
      <span className="sp"><Link to="/tasks">看日志 →</Link></span>
    </div>
  );
}

// ---------------------------------------------------------------- 今日摘要（总览页）
function Card({ k, v, s, alert, bar, go }: { k: string; v: ReactNode; s: ReactNode; alert?: boolean; bar?: number | null; go?: string }) {
  return (
    <a className={`bcard${alert ? " alert" : ""}`} href={go ? `#${go}` : undefined} onClick={(e) => { e.preventDefault(); if (go) document.getElementById(go)?.scrollIntoView({ behavior: "smooth" }); }}>
      <div className="k">{k}</div>
      <div className="v">{v}</div>
      {bar != null && !isNaN(bar) && <div className="pbar"><i style={{ width: `${Math.max(0, Math.min(100, bar))}%` }} /></div>}
      <div className="s">{s}</div>
    </a>
  );
}
function Delta({ v }: { v: number | null }) {
  if (v == null || isNaN(v)) return null;
  return <span className={`delta ${v > 0 ? "up" : v < 0 ? "down" : ""}`}>{v > 0 ? "+" : ""}{v}</span>;
}

export function Thermo({ c }: { c: Signals }) {
  const T = c.thermo.value;
  const ep = c.erp.pct, sp = c.logbias.stop_pct;
  return (
    <div className="thermo">
      <div className="tt"><b>市场综合温度</b><span className="tv">{T}</span><small>{c.thermo.label} · 0=冰点（机会）/ 100=过热（拥挤）· 估值分位 + 行业广度 + 周RSI 等权</small></div>
      <div className="tbar"><i style={{ left: `${Math.max(0, Math.min(99, T))}%` }} /></div>
      <div className="tags">
        <b>分量：</b>
        {ep == null ? <Tag k="grey">估值 无数据</Tag> : ep > 70 ? <Tag k="green">估值 偏宜（分位 {ep}%）</Tag> : ep < 30 ? <Tag k="red">估值 偏贵（分位 {ep}%）</Tag> : <Tag k="grey">估值 中性（分位 {ep}%）</Tag>}
        {sp == null ? <Tag k="grey">广度 无数据</Tag> : sp > 40 ? <Tag k="stop">广度 偏弱（止损 {sp}%）</Tag> : <Tag k="grey">广度 健康（止损 {sp}%）</Tag>}
        {c.odds.g1 && <span>风格·成长/价值 <OddsTag t={c.odds.g1.tag} /></span>}
        {c.odds.g2 && <span>风格·双创/红利 <OddsTag t={c.odds.g2.tag} /></span>}
      </div>
    </div>
  );
}
function OddsTag({ t }: { t: { key: string; text: string } }) {
  return <Tag k={t.key === "hot" ? "red" : t.key === "dip" ? "green" : "grey"}>{t.text}</Tag>;
}

export function SummaryCards({ c, link = true }: { c: Signals; link?: boolean }) {
  const go = (id: string) => (link ? id : undefined);
  const a = c.anchor;
  const erpPct = c.erp.pct ?? 50;
  const erpTag = erpPct < 30 ? <Tag k="red">偏贵</Tag> : erpPct > 70 ? <Tag k="green">偏宜</Tag> : <Tag k="grey">中性</Tag>;
  const roll = c.roll3y;
  const rsi = c.rsi_w.value;
  const lb = c.logbias;
  const liq = c.liquidity;
  const odds = (title: string, g: Signals["odds"]["g1"], id: string) =>
    g && (
      <Card k={`${title} · 40日差`} go={go(id)} alert={g.tag.key === "hot"} bar={g.pct}
        v={<>{g.spread == null ? "-" : `${f2s(g.spread)}%`}<Delta v={g.delta} /></>}
        s={<>全样本分位 {g.pct == null ? "-" : `${g.pct}%`} · <OddsTag t={g.tag} /></>} />
    );
  const dv = c.dividend;
  return (
    <div className="bgroups">
      <div className="bgroup"><h3>大势估值</h3><div className="bcards">
        <Card k={`全A 收盘 · ${c.asof.slice(5)}`} go={go("m1")} alert={(a.dev ?? 0) > 18} v={f2(a.close)}
          s={<>偏离锚 {f2s(a.dev)}% · 距上轨 {f2s(a.up_dist)}%{a.near_upper && <> · <Tag k="red">逼近上轨</Tag></>}</>} />
        <Card k="A股ERP" go={go("n0")} bar={c.erp.pct}
          v={<>{c.erp.value == null ? "-" : f2s(c.erp.value)}<Delta v={c.erp.value != null && c.erp.prev != null ? +(c.erp.value - c.erp.prev).toFixed(2) : null} /></>}
          s={c.erp.value == null ? "越低越贵" : <>历史分位 {erpPct}% · 越低越贵 {erpTag}</>} />
        <Card k="三年滚动年化收益率" go={go("m4")} v={<>{roll == null ? "-" : f2s(roll)}<small>%</small></>}
          s={roll == null ? <Tag k="grey">无数据</Tag> : roll > 30 ? <Tag k="red">泡沫区</Tag> : roll < -10 ? <Tag k="green">抄底区</Tag> : <Tag k="grey">常态</Tag>} />
      </div></div>
      <div className="bgroup"><h3>情绪与广度</h3><div className="bcards">
        <Card k="周线 RSI 14" go={go("m3")} bar={rsi == null ? null : Math.max(0, Math.min(100, rsi))}
          v={<>{rsi == null ? "-" : f2(rsi)}<Delta v={rsi != null && c.rsi_w.prev != null ? +(rsi - c.rsi_w.prev).toFixed(1) : null} /></>}
          s={<>70 超买 / 30 超卖{c.rsi_w.prev != null ? ` · 上期 ${f2(c.rsi_w.prev)}` : ""} {rsi == null ? null : rsi >= 70 ? <Tag k="red">超买</Tag> : rsi <= 30 ? <Tag k="green">超卖</Tag> : <Tag k="grey">中性</Tag>}</>} />
        <Card k={`行业偏离度 ${(lb.date ?? "").slice(5)}`} alert={lb.overheated > 0} bar={lb.stop_pct}
          v={<><span className="hot">{lb.overheated}</span><small> 过热</small> · <span className="stop">{lb.stoploss}</span><small> 止损</small></>}
          s={<>广度：止损占比 {lb.stop_pct == null ? "-" : `${lb.stop_pct}%`}（上期 {lb.prev_stop}）· {lb.stop_names.length ? lb.stop_names.slice(0, 2).join("、") + (lb.stop_names.length > 2 ? " 等" : "") : "暂无"}，详见行业轮动</>} />
        <Card k="剩余流动性（M2−GDP）" go={go("n3")} v={<>{liq.value == null ? "-" : f2s(liq.value)}<small>%</small></>}
          s={liq.value == null ? "M2同比−GDP同比" : <>季度环比 {liq.delta == null ? "-" : f2s(liq.delta)}pct {liq.delta == null ? <Tag k="grey">持平</Tag> : liq.delta > 0.2 ? <Tag k="blue">↑ 宽松</Tag> : liq.delta < -0.2 ? <Tag k="grey">↓ 收紧</Tag> : <Tag k="grey">持平</Tag>}</>} />
      </div></div>
      <div className="bgroup"><h3>风格赔率</h3><div className="bcards">
        {odds("成长 vs 价值", c.odds.g1, "so1")}
        {odds("双创50 vs 红利", c.odds.g2, "so2")}
        {dv && dv.spread != null && (
          <Card k="红利股债收益差 · σ位置" bar={dv.pos} v={`${f2s(dv.spread)}%`}
            s={<>{dv.band ?? "-"} {dv.key === "dip" ? <Tag k="green">低估</Tag> : dv.key === "hot" ? <Tag k="red">偏贵</Tag> : <Tag k="grey">中性</Tag>}</>} />
        )}
      </div></div>
    </div>
  );
}

// ---------------------------------------------------------------- 各面板的动态说明（旧看板的 d-xx 行）
function Html({ html }: { html: string }) {
  return <div className="desc" dangerouslySetInnerHTML={{ __html: html }} />;
}
function tagHtml(k: string, t: string) {
  return `<span class="btag ${k}">${esc(t)}</span>`;
}
function dynamicDesc(id: string, d: Legacy, st: PanelState, sig?: Signals): string | null {
  if (id === "n0" && sig) {
    const e = sig.erp;
    if (e.value == null) return "ERP 数据未生成。";
    const tag = e.pct == null ? tagHtml("grey", "分位 -") : e.pct < 30 ? tagHtml("red", "偏贵") : e.pct > 70 ? tagHtml("green", "偏宜") : tagHtml("grey", "中性");
    const dl = e.prev != null ? ` <span class="delta ${e.value - e.prev > 0 ? "up" : "down"}">${f2s(+(e.value - e.prev).toFixed(2))}</span>` : "";
    return `最新（${esc(e.date || sig.asof)}）· <b>ERP ${f2s(e.value)}%${dl}</b>（历史分位 ${e.pct == null ? "-" : e.pct + "%"} · 越高越便宜） ${tag}`;
  }
  if ((id === "so1" || id === "so2") && d.style_odds) {
    const G = d.style_odds[id === "so1" ? "g1" : "g2"];
    if (!G?.spread?.length) return null;
    const n = G.spread.length - 1, sp = G.spread[n], rsi = G.rsi[n];
    let t = tagHtml("grey", "中性区间");
    if (sp == null) t = tagHtml("grey", "无数据");
    else if (sp > G.p90) t = rsi != null && rsi > 70 ? tagHtml("red", "过热 · 双共振") : tagHtml("red", "偏贵（>P90）");
    else if (sp < G.p10) t = rsi != null && rsi < 30 ? tagHtml("green", "超跌 · 高赔率") : tagHtml("green", "偏宜（<P10）");
    return `最新（${esc(G.end)}）· <b>40日差 ${f2s(sp)}%</b>（全样本分位 ${G.last_pct == null ? "-" : G.last_pct + "%"}）· RSI14 ${rsi == null ? "-" : f2(rsi)} · 赔率状态 ${t}`;
  }
  if (/^s\d$/.test(id) && d.sectors) {
    const s = d.sectors[+id.slice(1)];
    if (!s) return null;
    const last = lastNotNull(s.dev).v;
    const pct = last == null ? null : +(last * 100).toFixed(2);
    const tag = pct == null ? "" : " " + tagHtml(pct > 0 ? "red" : pct < 0 ? "green" : "grey", (pct > 0 ? "+" : "") + pct.toFixed(2) + "%");
    return `${s.code ? esc(s.code) + " · " : ""}偏离度 &gt;0 = 收盘价高于 20 日均线（对数口径）${pct == null ? "" : "；最新 " + s.dates[s.dates.length - 1] + tag}`;
  }
  const L = d.liquor;
  if (id === "lq1" && L) {
    const li = lastNotNull(L.pe.pe);
    const tag = li.v == null ? tagHtml("grey", "无数据") : li.v < 18 ? tagHtml("green", "底部区间") : li.v > 25 ? tagHtml("red", "高估区间") : tagHtml("grey", "中性区间");
    return `申万白酒Ⅱ(801125.SI) PE(TTM) 按年叠画（横轴 1月1日 → 12月31日）；最新 <b>${li.v == null ? "-" : f2(li.v) + "x（" + L.pe.dates[li.i] + "）"}</b> ${tag}。跌破 <b>18x</b> 进入底部区间，超过 <b>25x</b> 进入高估区间。`;
  }
  if (id === "lq2" && L) {
    const r1 = lastNotNull(L.maotai.ratio), r2 = lastNotNull(L.maotai.relpe);
    return `批价/出厂价 最新 <b>${r1.v == null ? "-" : f2(r1.v)}</b>（${L.maotai.dates[r1.i] || "-"}）· 茅台PE/沪深300 最新 <b>${r2.v == null ? "-" : f2(r2.v)}</b>（${L.maotai.dates[r2.i] || "-"}）。批价为日历日频（周末与缺报价日沿用最近值）。`;
  }
  if (id === "lq3" && L) {
    const b = L.boat;
    return `对标起点 <b>2012.03.01 ↔ ${esc(b.anchor_new)}</b>，交易日对交易日：左轴上一轮（${b.left_dates[0]} ~ ${b.left_dates[b.left_dates.length - 1]}，共 ${b.left_dates.length} 个交易日），右轴本轮（${b.right_dates[0]} ~ ${b.right_dates[b.right_dates.length - 1]}，共 ${b.right_vals.length} 个交易日）。「次月推演」取同一锚点后 <b>21 个交易日</b>（约一个月）的对标涨幅，并以 ±10 个交易日加窗取中位以降噪：中位 ≥+2% 记上涨、≤−2% 记下跌、其余震荡。`;
  }
  if (id === "hog" && d.hog) {
    const lead = hogLead(d, st);
    return `左轴 能繁母猪存栏同比（<b>倒置刻度</b>：向上=存栏收缩，并<b>前移 ${lead} 个月</b>——当期存栏指引 ${lead} 个月后的猪价）；右轴 猪肉CPI当月同比（现实值，截至 ${esc(d.hog.last_cpi || "-")}）。右侧浅色区为存栏指引区间。能繁母猪为季频发布，未更新月份按缺失处理。双轴 0% 基准线已对齐。`;
  }
  return null;
}

// ---------------------------------------------------------------- 图表面板
function ChartPanel({ p, d, sig, asof, themeKey }: { p: Panel; d: Legacy; sig?: Signals; asof: string; themeKey: string }) {
  const [st, setSt] = useState<PanelState>({ start: p.default_start ?? "all", ymode: p.ymodes?.[0]?.[0], normBase: null, lead: null });
  const ref = useRef<ChartHandle>(null);
  const option = useMemo(() => buildOption(p.id, d, st), [p.id, d, st, themeKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const dyn = dynamicDesc(p.id, d, st, sig);
  // n1 归一化：缩放后以新视窗起点重定基，只换序列数据，不动缩放位置
  const onZoom = p.id === "n1" && st.ymode !== "raw"
    ? (chart: any, start: string | null) => {
        if (!start || start === st.normBase) return;
        const o = buildOption("n1", d, { ...st, normBase: start });
        if (o) chart.setOption({ series: o.series }, { notMerge: false });
      }
    : undefined;
  const h = p.size ? HEIGHT[p.size] : /^s\d$/.test(p.id) ? HEIGHT.sector : HEIGHT.normal;
  return (
    <section className={`bpanel${p.half ? " half" : ""}`} id={p.id}>
      <h2>{p.title}</h2>
      {dyn ? <Html html={dyn} /> : p.desc && <div className="desc">{p.desc}</div>}
      {dyn && p.desc && <div className="desc sub">{p.desc}</div>}
      {p.note && <details className="doc"><summary>口径与读图</summary><div>{p.note}</div></details>}
      <div className="controls">
        {p.ymodes && (
          <div className="seg"><label>{p.id === "n1" ? "口径" : p.id === "n4" ? "右轴" : "纵轴"}</label>
            {p.ymodes.map(([v, lb]) => <button key={v} className={st.ymode === v ? "on" : ""} onClick={() => setSt({ ...st, ymode: v, normBase: null })}>{lb}</button>)}
          </div>
        )}
        {p.leads && (
          <div className="seg">
            {p.leads.map((n) => <button key={n} className={hogLead(d, st) === n ? "on" : ""} onClick={() => setSt({ ...st, lead: n })}>前移 {n}M</button>)}
          </div>
        )}
        <div className="seg">
          {p.starts && <><label>起点</label>{p.starts.map((v) => <button key={v} className={st.start === v ? "on" : ""} onClick={() => setSt({ ...st, start: v, normBase: null })}>{START_LABEL[v] ?? v}</button>)}</>}
          <button onClick={() => ref.current?.png(`${p.id}_${asof}`)} title="导出图片">⇩ PNG</button>
        </div>
      </div>
      {option ? <Chart ref={ref} option={option} height={h} onZoomStart={onZoom} /> : <div className="muted">这张图没有数据。</div>}
    </section>
  );
}

// ---------------------------------------------------------------- 表格
function LogbiasTable({ d }: { d: Legacy }) {
  const lb = d.logbias;
  const [filter, setFilter] = useState("all");
  const [q, setQ] = useState("");
  const [desc, setDesc] = useState(true);
  const asc = lb.dates.map((_: string, i: number) => i).sort((a: number, b: number) => (lb.dates[a] < lb.dates[b] ? -1 : lb.dates[a] > lb.dates[b] ? 1 : 0));
  const dNew = asc.length ? asc[asc.length - 1] : -1;
  const dBase = asc.length > 1 ? asc[0] : -1;
  const [sort, setSort] = useState<{ di: number; dir: number }>({ di: -1, dir: -1 });
  const sd = sort.di < 0 ? dNew : sort.di;
  const order: number[] = desc ? [...asc].reverse() : asc;
  let rows = lb.values.map((vals: any[], ri: number) => ({ ri, vals }));
  if (filter !== "all" && dNew >= 0) {
    rows = rows.filter((r: any) => {
      const v = r.vals[dNew];
      if (v == null) return false;
      return filter === "hot" ? v >= 15 : filter === "main" ? v > 5 && v < 15 : v <= -5;
    });
  }
  if (q) {
    const s = q.toLowerCase();
    rows = rows.filter((r: any) => (lb.names[r.ri] || "").toLowerCase().includes(s) || (lb.codes[r.ri] || "").toLowerCase().includes(s));
  }
  if (sd >= 0) {
    rows.sort((x: any, y: any) => {
      const a = x.vals[sd], b = y.vals[sd];
      if (a == null && b == null) return 0;
      if (a == null) return 1;
      if (b == null) return -1;
      return (b - a) * sort.dir;
    });
  }
  return (
    <>
      <div className="controls">
        <div className="legend">
          <span><i className="hot" />过热 ≥15</span><span><i className="warm" />主线 &gt;5</span><span><i className="cool" />止损 ≤−5</span>
        </div>
        <div className="seg">
          {[["all", "全部"], ["hot", "过热"], ["main", "主线"], ["stop", "止损"]].map(([f, lb2]) => <button key={f} className={filter === f ? "on" : ""} onClick={() => setFilter(f)}>{lb2}</button>)}
        </div>
        <input type="search" placeholder="搜索行业…" value={q} onChange={(e) => setQ(e.target.value.trim())} />
        <button className="ghost" onClick={() => setDesc(!desc)}>日期：{desc ? "最新在前" : "最早在前"}</button>
      </div>
      <div className="btable"><table className="lb">
        <thead><tr><th className="c">指数代码</th><th className="c">行业名称</th><th className="c">5日Δ</th>
          {order.map((di) => (
            <th key={di} onClick={() => setSort(sd === di ? { di, dir: -sort.dir } : { di, dir: -1 })}>
              {lb.dates[di]}{sd === di ? (sort.dir < 0 ? " ↓" : " ↑") : ""}
            </th>
          ))}
        </tr></thead>
        <tbody>
          {rows.map((r: any) => {
            const vn = dNew >= 0 ? r.vals[dNew] : null, vp = dBase >= 0 ? r.vals[dBase] : null;
            const dv = vn == null || vp == null ? null : +(vn - vp).toFixed(2);
            return (
              <tr key={r.ri}>
                <td className="c">{lb.codes[r.ri]}</td><td className="c">{lb.names[r.ri]}</td>
                <td className={`d5 ${dv == null ? "" : dv > 0 ? "up" : dv < 0 ? "down" : ""}`}>{dv == null ? "-" : (dv > 0 ? "+" : "") + dv.toFixed(2)}</td>
                {order.map((di) => {
                  const v = r.vals[di];
                  if (v == null) return <td key={di}>-</td>;
                  return <td key={di} className={v >= 15 ? "hot" : v > 5 ? "warm" : v <= -5 ? "cool" : ""}>{v.toFixed(2)}</td>;
                })}
              </tr>
            );
          })}
          {!rows.length && <tr><td className="c" colSpan={order.length + 3}>无匹配行业</td></tr>}
        </tbody>
      </table></div>
    </>
  );
}

function fmtCell(v: any, kind?: string): string {
  if (v == null || v === "") return "-";
  if (typeof v === "number") {
    if (kind === "pct") return (v * 100).toFixed(2) + "%";
    if (kind === "mcap") return v >= 1000 ? v.toFixed(0) : v.toFixed(1);
    return v.toFixed(2);
  }
  return String(v);
}
function ForecastTable({ d }: { d: Legacy }) {
  let cur = "";
  return (
    <div className="btable"><table className="lb">
      <thead><tr><th className="c">板块</th><th className="c">代码</th><th className="c">公司</th><th>总市值(亿元)</th><th>净利 26E</th><th>净利 27E</th><th>PE(27E)</th><th className="hlt">稳态利润</th><th>稳态PE</th><th>分红 26E</th><th>股息率 26E</th></tr></thead>
      <tbody>
        {d.liquor.forecast.map((r: any, i: number) => {
          const g = r.group !== cur ? r.group : "";
          cur = r.group;
          return (
            <tr key={i}>
              <td className="c">{g && <b>{g}</b>}</td><td className="c">{r.code}</td><td className="c">{r.name}</td>
              <td>{fmtCell(r.mcap, "mcap")}</td><td>{fmtCell(r.np26)}</td><td>{fmtCell(r.np27)}</td><td>{fmtCell(r.pe)}</td>
              <td className="hlt">{fmtCell(r.ssp)}</td><td>{fmtCell(r.sspe)}</td><td>{fmtCell(r.div, "pct")}</td><td>{fmtCell(r.dy, "pct")}</td>
            </tr>
          );
        })}
      </tbody>
    </table></div>
  );
}

function LiquorCards({ sig }: { sig?: Signals }) {
  if (!sig) return null;
  const pe = sig.liquor_pe, b = sig.boat;
  return (
    <div className="bcards">
      <Card go="lq1" k={`白酒 PE(TTM)${pe ? " · " + pe.date.slice(5) : ""}`} v={pe ? <>{f2(pe.pe)}<small>x</small></> : "-"}
        s={pe ? `${pe.tag} · 距 ${pe.line}x ${pe.line === 18 ? "低估" : "高估"}线 ${f2s(pe.dist)}%` : "18x 低估 / 25x 高估"} />
      <Card go="lq3" k="白酒 · 次月推演（刻舟求剑）" v={b?.verdict ? <span className={b.verdict === "上涨" ? "hot" : b.verdict === "下跌" ? "good" : "muted"}>{b.verdict}</span> : "-"}
        s={b ? `对标后21日 ${f2s(b.base)}% · 加窗中位 ${f2s(b.med)}% · 区间 ${f2s(b.lo)}% ~ ${f2s(b.hi)}%（n=${b.n} · 推演涨跌，非涨跌语义色）` : "对标后 21 日涨幅推演"} />
    </div>
  );
}

// ---------------------------------------------------------------- 分页
function PageBody({ page, sig, themeKey }: { page: BoardPage; sig?: Signals; themeKey: string }) {
  const d = useMemo(() => toLegacy(page), [page]);
  const asof = page.data_date ?? "";
  const panels = page.charts.panels;
  const out: ReactNode[] = [];
  let halves: ReactNode[] = [];
  const flush = () => {
    if (halves.length) out.push(<div className="bgrid2" key={`g${out.length}`}>{halves}</div>);
    halves = [];
  };
  for (const p of panels) {
    let node: ReactNode = null;
    if (p.kind === "summary") node = sig ? <div id="summary" key={p.id}><Thermo c={sig} /><SummaryCards c={sig} /></div> : null;
    else if (p.kind === "head") node = (
      <div className="bhead" id={p.id} key={p.id}><h2>{p.title}</h2>{p.desc && <p>{p.desc}</p>}
        {p.note && <details className="doc"><summary>口径与读图</summary><div>{p.note}</div></details>}</div>
    );
    else if (p.kind === "cards") node = <LiquorCards key={p.id} sig={sig} />;
    else if (p.kind === "table") node = (
      <section className="bpanel" id={p.id} key={p.id}><h2>{p.title}</h2>{p.desc && <div className="desc">{p.desc}</div>}
        {p.id === "m5" ? <LogbiasTable d={d} /> : <ForecastTable d={d} />}</section>
    );
    else node = (
      <ErrorBoundary key={`${p.id}-${page.version}`} label={`“${p.title}”`} resetKey={d}>
        <ChartPanel p={p} d={d} sig={sig} asof={asof} themeKey={themeKey} />
      </ErrorBoundary>
    );
    if (p.half) halves.push(node);
    else {
      flush();
      out.push(node);
    }
  }
  flush();
  return (
    <>
      <nav className="anchors">
        {panels.filter((p) => p.kind !== "cards").map((p) => (
          <a key={p.id} href={`#${p.id}`} onClick={(e) => { e.preventDefault(); document.getElementById(p.id)?.scrollIntoView({ behavior: "smooth" }); }}>{p.nav}</a>
        ))}
      </nav>
      {out}
    </>
  );
}

export function Board() {
  const { page = "overview" } = useParams();
  const key = page as PageKey;
  const { data: s } = useSystemStatus();
  const app = s?.apps.find((a) => a.id === "board");
  const idx = useBoardIndex();
  const valid = TABS.some((t) => t.key === key);
  const q = useBoardPage(key, valid);
  const { theme, pal } = useUi();
  const dark = resolveTheme(theme, matchMedia("(prefers-color-scheme: dark)").matches) === "dark";
  setSkin(dark);
  if (!valid) return <Navigate to="/board/overview" replace />;
  const info = idx.data?.pages.find((p) => p.key === key);
  const notBuilt = q.error instanceof ApiError && q.error.status === 404;
  const src = idx.data?.source;
  return (
    <>
      <div className="ph">
        <div>
          <h1>A股看板</h1>
          <div className="meta" style={{ marginTop: 6 }}>
            {info?.data_date ? <span>数据截至 <b>{info.data_date}</b></span> : <span>还没有生成</span>}
            {info?.created_at && <span>生成于 {info.created_at.slice(0, 16).replace("T", " ")}</span>}
            {src && <span title={`修改于 ${src.modified_at}`}>来源 {src.file}</span>}
            {info?.version && <Link to="/data">{info.id} · {info.version}{info.quality === "warning" ? "（有警告）" : ""}</Link>}
          </div>
        </div>
        {app?.level === "full" && <BuildButton />}
      </div>
      <DegradeBanner app={app} />
      <LastRunNote />
      <div className="btabs">
        {TABS.map((t) => <Link key={t.key} to={`/board/${t.key}`} className={t.key === key ? "on" : ""}>{t.label}</Link>)}
      </div>
      {q.isLoading && <div className="muted">加载中…</div>}
      {notBuilt && (
        <div className="card">
          <div className="ch"><h3>还没有生成看板</h3></div>
          <p className="muted" style={{ margin: 0 }}>
            {app?.level === "full"
              ? "点“生成看板”：读取看板取数表，按 engine.py 原口径计算后写入工作区，之后每次刷新 Wind 并保存 Excel 再点一次即可。"
              : "本机没有登记看板取数表。到数据中心登记 database01.xlsx 后就能生成。"}
          </p>
          {app?.level === "full" && <BuildButton />}
        </div>
      )}
      {q.error && !notBuilt && <div className="banner err">{(q.error as Error).message}</div>}
      {q.data && <PageBody page={q.data} sig={idx.data?.signals ?? undefined} themeKey={`${dark}-${pal}`} />}
    </>
  );
}
