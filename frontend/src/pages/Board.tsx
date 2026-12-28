/* eslint-disable @typescript-eslint/no-explicit-any */
// A股看板：五个页签按投资体系排（总结论、大势研判、牛熊八段、风格研判、行业与大类），图表口径与 A股看板.html 一致。
// 数据仍按五个分页存放，一个页签里的图可以来自不同分页，排法在 board/layout.ts。
import { useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, Navigate, useLocation, useNavigate, useParams } from "react-router-dom";
import { useBoardIndex, useBoardPage, type BoardPage, type PageKey, type Panel, type Signals } from "../api/board";
import { ApiError } from "../api/client";
import { useSystemStatus, useTaskAction, useTasks } from "../api/hooks";
import { Chart, type ChartHandle } from "../board/Chart";
import { buildOption, esc, f2, f2s, hogLead, lastNotNull, setSkin, type PanelState } from "../board/charts";
import { mergeLegacy, type Legacy } from "../board/legacy";
import { buildChipOption } from "../board/chips";
import { ChipCards, CustomPanel, FactorsNote, MainlineNote, StageRefs } from "../board/ChipsPanels";
import { Card, Thermo, SummaryCards } from "../board/Summary";
import { FindingsPanel } from "../board/Findings";
import { focusPanel } from "../board/focus";
import { GoContext, type GoOptions } from "../board/go";
import { isTab, panelIds, tabOf, TABS, type Item, type TabKey } from "../board/layout";
import { compareDev } from "../lib/logbias";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { DegradeBanner } from "../components/Status";
import { useChartTheme } from "../lib/chartStyle";

const START_LABEL: Record<string, string> = { all: "全部", "10y": "10年", "5y": "5年", "3y": "3年", "1y": "1年", "6m": "近半年", "3m": "近3月", "1m": "近1月", "1w": "近1周" };
const HEIGHT: Record<string, number> = { normal: 340, tall: 440, xltall: 520, sector: 380, huge: 680 };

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
      <button className="pri" disabled={!t || !!reason || action.isPending} title={reason ?? "读取看板取数表，按 engine.py 口径重算各分页"}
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
  const build = /^([kf]\d|p1$)/.test(p.id) ? buildChipOption : buildOption;
  // 从别处点过来时指定了口径（例如八段的 ERP 判定看 3 年滚动通道）
  const loc = useLocation();
  useEffect(() => {
    const want = loc.state as ({ panel?: string } & GoOptions) | null;
    if (want?.panel === p.id && want.ymode && p.ymodes?.some(([v]) => v === want.ymode)) setSt((old) => ({ ...old, ymode: want.ymode }));
  }, [loc.key, loc.state, p]);
  const option = useMemo(() => build(p.id, d, st), [build, p.id, d, st, themeKey]); // eslint-disable-line react-hooks/exhaustive-deps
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
      {p.id === "k2" && d.chips && <FactorsNote k={d.chips} />}
      {p.id === "f1" && d.regime && <MainlineNote r={d.regime} />}
      {p.note && <details className="doc"><summary>口径与读图</summary><div>{p.note}</div></details>}
      <div className="controls">
        {p.id === "m1" && d.chips && (
          <div className="seg"><label>八段底色</label>
            <button className={st.band ? "" : "on"} onClick={() => setSt({ ...st, band: false })}>关</button>
            <button className={st.band ? "on" : ""} onClick={() => setSt({ ...st, band: true })}>开</button>
          </div>
        )}
        {p.ymodes && (p.id !== "n0" || d.chips) && (
          <div className="seg"><label>{p.ylabel ?? (p.id === "n1" ? "口径" : p.id === "n4" ? "右轴" : "纵轴")}</label>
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
      {d.chips && <StageRefs id={p.id} k={d.chips} />}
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
    rows.sort((x: any, y: any) => compareDev(x.vals[sd], y.vals[sd], sort.dir));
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

// ---------------------------------------------------------------- 页签
const PAGE_KEYS: PageKey[] = ["overview", "rotation", "style", "topic", "chips"];
const SYSTEM = new Set(["c0", "p0", "p1", "p2", "d0", "c1"]);
const REGIME = new Set(["g0", "f0", "f1", "f2", "f3", "f4"]);
const OVERSEAS = new Set(["k11", "k14", "k15", "k16", "k17"]);

/** 这个面板现在有没有东西可画：面板在分页里，它要的那部分数据也算出来了。 */
function available(id: string, panels: Map<string, Entry>, d: Legacy): boolean {
  if (id === "ctx") return !!(d.system && d.chips);
  if (!panels.has(id)) return false;
  if (SYSTEM.has(id) && !(d.system && d.chips)) return false;
  if (id === "p2" && !d.system.defense) return false;
  if (REGIME.has(id) && !d.regime) return false;
  if (OVERSEAS.has(id) && !d.overseas) return false;
  if ((id === "k12" || id === "k13") && !d.chips?.nature) return false;
  return true;
}

interface Entry {
  p: Panel;
  page: BoardPage;
}

/** 八段页顶上的一句大势背景。 */
function Context({ d }: { d: Legacy }) {
  const s = d.system, next = d.chips.stage.info[s.next];
  return (
    <p className="knote" id="ctx">
      大势背景：执行仓位 <b>{s.run}{s.guard ? "，极度防御" : ""}</b>，方向 <b>{s.direction.verdict}</b>。八段在此基础上判断走到哪一步、该做什么；下一段是第 {s.next} 段（{next[0]}）。
    </p>
  );
}

function PageBody({ tab, pages, sig, themeKey, findings }: { tab: TabKey; pages: BoardPage[]; sig?: Signals; themeKey: string; findings: ReactNode }) {
  const d = useMemo(() => mergeLegacy(pages), [pages]);
  const panels = useMemo(() => new Map<string, Entry>(pages.flatMap((page) => page.charts.panels.map((p) => [p.id, { p, page }] as const))), [pages]);
  const go = useContext(GoContext);
  const items = TABS.find((t) => t.key === tab)!.items;
  const shown = (id: string) => available(id, panels, d);
  const chipsPage = pages.find((x) => x.key === "chips");

  const render = (id: string): ReactNode => {
    if (id === "ctx") return <Context key={id} d={d} />;
    const { p, page } = panels.get(id)!;
    if (p.kind === "summary") return sig ? <div id="summary" key={id}><Thermo c={sig} /><SummaryCards c={sig} /><ChipCards d={d} /></div> : null;
    if (p.kind === "custom") return (
      <ErrorBoundary key={`${id}-${page.version}`} label={`“${p.title}”`} resetKey={d}>
        <section className={id === "c0" ? "c0sec" : "bpanel"} id={id}>
          {id !== "c0" && <h2>{p.title}</h2>}
          {id !== "c0" && p.desc && <div className="desc">{p.desc}</div>}
          {p.note && id !== "c0" && <details className="doc"><summary>口径与读图</summary><div>{p.note}</div></details>}
          <CustomPanel id={id} d={d} warnings={chipsPage?.warnings.length ?? 0} />
        </section>
      </ErrorBoundary>
    );
    if (p.kind === "head") return (
      <div className="bhead" id={id} key={id}><h2>{p.title}</h2>{p.desc && <p>{p.desc}</p>}
        {p.note && <details className="doc"><summary>口径与读图</summary><div>{p.note}</div></details>}</div>
    );
    if (p.kind === "cards") return <LiquorCards key={id} sig={sig} />;
    if (p.kind === "table") return (
      <section className="bpanel" id={id} key={id}><h2>{p.title}</h2>{p.desc && <div className="desc">{p.desc}</div>}
        {id === "m5" ? <LogbiasTable d={d} /> : <ForecastTable d={d} />}
        {d.chips && <StageRefs id={id} k={d.chips} />}</section>
    );
    return (
      <ErrorBoundary key={`${id}-${page.version}`} label={`“${p.title}”`} resetKey={d}>
        <ChartPanel p={p} d={d} sig={sig} asof={page.data_date ?? ""} themeKey={themeKey} />
      </ErrorBoundary>
    );
  };

  /** 半宽的面板相邻两个并排。 */
  const layout = (ids: string[]): ReactNode[] => {
    const out: ReactNode[] = [];
    let halves: ReactNode[] = [];
    const flush = () => {
      if (halves.length) out.push(<div className="bgrid2" key={`g${out.length}`}>{halves}</div>);
      halves = [];
    };
    for (const id of ids) {
      const node = render(id);
      if (panels.get(id)?.p.half) halves.push(node);
      else {
        flush();
        out.push(node);
      }
    }
    flush();
    return out;
  };

  // 按分组标题切段：一段里没有可画的面板，标题也不显示
  const blocks: ReactNode[] = [];
  let head: Extract<Item, { head: string }> | null = null;
  let run: string[] = [];
  let body: ReactNode[] = [];
  const flushRun = () => {
    body.push(...layout(run));
    run = [];
  };
  const flushHead = () => {
    flushRun();
    if (body.length) {
      if (head) blocks.push(<div className="bhead" id={head.id} key={head.id}><h2>{head.head}</h2>{head.desc && <p>{head.desc}</p>}</div>);
      blocks.push(<div className="bsec" key={`${head?.id ?? "top"}-body`}>{body}</div>);
    }
    body = [];
  };
  for (const item of items) {
    if (typeof item === "string") {
      if (shown(item)) run.push(item);
    } else if ("fold" in item) {
      const inner = item.items.filter(shown);
      if (!inner.length) continue;
      flushRun();
      body.push(<details className="bfold" id={item.id} key={item.id}><summary>{item.fold}</summary><div className="bsec">{layout(inner)}</div></details>);
    } else {
      flushHead();
      head = item;
    }
  }
  flushHead();

  // 从别处点过来：页签画好以后滚到对应的图。图表高度固定，不会再把位置顶开
  const loc = useLocation();
  const target = (loc.state as { panel?: string } | null)?.panel;
  useEffect(() => {
    if (target) focusPanel(target);
  }, [target, loc.key]);
  return (
    <>
      <nav className="anchors">
        {panelIds(items).filter((id) => panels.has(id) && shown(id) && panels.get(id)!.p.kind !== "cards").map((id) => (
          <a key={id} href={`#${id}`} onClick={(e) => { e.preventDefault(); go(id); }}>{panels.get(id)!.p.nav}</a>
        ))}
      </nav>
      {tab !== "overview" && findings}
      {blocks}
      {tab === "overview" && findings}
    </>
  );
}

/** 筹码分页没跟上其他分页时说清楚，不让旧数据看起来像新的。 */
function ChipsStale({ pages }: { pages?: { key: PageKey; data_date?: string | null }[] }) {
  const main = pages?.find((p) => p.key === "overview")?.data_date;
  const mine = pages?.find((p) => p.key === "chips")?.data_date;
  if (!main || !mine || main === mine) return null;
  return <div className="banner">总结论、八段和风格判定的数据还停在 {mine}（其他部分是 {main}）。上次生成时这部分没有算出来，原因见任务日志。</div>;
}

function useAllPages() {
  const overview = useBoardPage("overview");
  const rotation = useBoardPage("rotation");
  const style = useBoardPage("style");
  const topic = useBoardPage("topic");
  const chips = useBoardPage("chips");
  return { overview, rotation, style, topic, chips };
}

export function Board() {
  const { page = "overview" } = useParams();
  const tab: TabKey = isTab(page) ? page : "overview";
  useChartTheme(); // 换配色时外壳不再整页重挂，靠它重画本页
  const { data: s } = useSystemStatus();
  const app = s?.apps.find((a) => a.id === "board");
  const idx = useBoardIndex();
  const q = useAllPages();
  const loc = useLocation();
  const navigate = useNavigate();
  const go = useCallback((id: string, opts?: GoOptions) => {
    const to = tabOf(id) ?? tab;
    navigate(`/board/${to}`, { state: { panel: id, ...opts }, replace: to === tab });
  }, [navigate, tab]);
  const loading = PAGE_KEYS.some((k) => q[k].isLoading);
  const data = PAGE_KEYS.map((k) => q[k].data);
  // 数组按内容记忆，避免每次渲染都重算整份数据
  const pages = useMemo(() => data.filter((x): x is BoardPage => !!x), data); // eslint-disable-line react-hooks/exhaustive-deps
  // 换配色时外壳先改 data-theme 再整页重挂，这里直接读实际生效的那套
  const dark = document.documentElement.dataset.theme !== "light";
  setSkin(dark);
  if (!isTab(page)) {
    // 旧链接：行业轮动、行业专题并进了“行业与大类”，带着目标图的按图找页签
    const panel = (loc.state as { panel?: string } | null)?.panel;
    const to = (panel && tabOf(panel)) || (page === "rotation" || page === "topic" ? "thematic" : "overview");
    return <Navigate to={`/board/${to}`} state={loc.state} replace />;
  }
  const info = idx.data?.pages.find((p) => p.key === "overview");
  const notBuilt = q.overview.error instanceof ApiError && q.overview.error.status === 404;
  const chipsMissing = !notBuilt && q.chips.error instanceof ApiError && q.chips.error.status === 404;
  const failed = PAGE_KEYS.map((k) => q[k].error).find((e) => e && !(e instanceof ApiError && e.status === 404));
  const noSystem = !!q.chips.data && !q.chips.data.charts.meta.system;
  const src = idx.data?.source;
  const findings = idx.data && tab !== "chips" && (
    <FindingsPanel f={idx.data.findings} error={idx.data.findings_error} match={tab === "overview" ? undefined : (c) => tabOf(c.panel) === tab} />
  );
  return (
    <GoContext.Provider value={go}>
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
        {TABS.map((t) => <Link key={t.key} to={`/board/${t.key}`} className={t.key === tab ? "on" : ""}>{t.label}</Link>)}
      </div>
      {loading && <div className="muted">加载中…</div>}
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
      {chipsMissing && <div className="banner">这次的看板没有生成“筹码与周期”，总结论、八段和风格判定暂时看不到：取数表缺对应分表，或计算没有通过。重新生成后到任务日志看原因。</div>}
      {noSystem && <div className="banner">总结论、仓位和方向还没有算出来：当前看板是旧版生成的，点“生成看板”重新生成一次。</div>}
      {failed && <div className="banner err">{(failed as Error).message}</div>}
      {!notBuilt && <ChipsStale pages={idx.data?.pages} />}
      {!loading && q.overview.data && <PageBody key={tab} tab={tab} pages={pages} sig={idx.data?.signals ?? undefined} themeKey={String(dark)} findings={findings || null} />}
    </GoContext.Provider>
  );
}
