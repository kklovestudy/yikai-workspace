/* eslint-disable @typescript-eslint/no-explicit-any */
// “筹码与周期”和风格判定的图（k1–k17、f1、f2、f4）：从 A股看板.html（2026-12-28 版）移植。
// 图形约定：不同量纲上下分栏、共用时间轴，不做双轴。
import {
  STAGE_KEYS, applyZoomStart, baseTooltip, cssVar, esc, f2s, hexA, stageColor, stageMarkArea, startValueOf,
  timeAxis, tipDate, valAxis, zoomCfg, type PanelState,
} from "./charts";
import type { Legacy } from "./legacy";

export const GROUP_VAR: Record<string, string> = { "科技成长": "--c1", "周期资源": "--c3", "消费医药": "--c4", "金融红利": "--c2", "其他": "--neutral" };

const narrow = () => window.innerWidth <= 768;

function pair(ds: string[], vs: any[]): any[] {
  const out: any[] = [];
  for (let i = 0; i < ds.length; i++) if (vs[i] != null) out.push([ds[i], vs[i]]);
  return out;
}
function kLine(name: string, ds: string[], vs: any[], color: string, extra?: any): any {
  const c = cssVar(color);
  return { name, type: "line", symbol: "none", data: pair(ds, vs), itemStyle: { color: c }, lineStyle: { color: c, width: 1.7 }, z: 5, ...extra };
}
/** 正负柱：正用 --c1、负用 --c2；one 给定时单色。 */
function kBar(name: string, ds: string[], vs: any[], one?: string): any {
  const p = cssVar(one || "--c1"), n = cssVar("--c2");
  return {
    name, type: "bar", barMaxWidth: 14, itemStyle: { color: p }, z: 4,
    data: pair(ds, vs).map((x) => ({ value: x, itemStyle: { color: one || x[1] >= 0 ? p : n, borderRadius: x[1] >= 0 ? [2, 2, 0, 0] : [0, 0, 2, 2] } })),
  };
}
function kMark(lines: { y?: number; x?: string; n?: string }[]): any {
  return {
    silent: true, symbol: "none", label: { color: cssVar("--ink2"), fontSize: 10, formatter: "{b}", position: "insideEndTop" },
    data: lines.map((l) => ({
      name: l.n || "", lineStyle: { color: cssVar("--ink2"), type: "dashed", width: 1 },
      ...(l.x ? { xAxis: l.x, label: { position: "end", distance: 1 } } : { yAxis: l.y }),
    })),
  };
}
/** 色块条：runs = [起, 止, 行号, 颜色, 文字] */
type Run = [string, string, number, string, string];
function kStrip(name: string, runs: Run[]): any {
  return {
    name, type: "custom", silent: true, clip: true, encode: { x: [0, 1], y: 2 }, z: 3, data: runs.map((r) => [r[0], r[1], r[2]]),
    renderItem: (p: any, api: any) => {
      const r = runs[p.dataIndex], a = api.coord([api.value(0), r[2]]), b = api.coord([api.value(1), r[2]]);
      const h = api.size([0, 1])[1] * 0.82, cs = p.coordSys;
      const x0 = Math.max(a[0], cs.x), x1 = Math.min(b[0], cs.x + cs.width), w = x1 - x0;
      if (w <= 0) return null;
      const children: any[] = [{ type: "rect", shape: { x: x0, y: a[1] - h / 2, width: Math.max(1, w - (w > 5 ? 2 : 0)), height: h, r: w > 8 ? 2 : 0 }, style: { fill: r[3] } }];
      if (r[4] && w > r[4].length * 11.5 + 4) children.push({ type: "text", style: { text: r[4], x: x0 + w / 2, y: a[1], textAlign: "center", textVerticalAlign: "middle", fill: cssVar("--ink"), font: "11px sans-serif" } });
      return { type: "group", children };
    },
  };
}
function runsOf(ds: string[], vs: any[], row: number, colorOf: (v: any) => string | null, textOf: (v: any) => string): Run[] {
  const out: Run[] = [];
  let s = 0;
  for (let i = 1; i <= vs.length; i++) {
    if (i === vs.length || vs[i] !== vs[s]) {
      const c = colorOf(vs[s]);
      if (c) out.push([ds[s], ds[Math.min(i, vs.length - 1)], row, c, textOf(vs[s])]);
      s = i;
    }
  }
  return out;
}

interface Pane {
  t: string;
  h?: number;
  s: any[];
  y?: any;
  rows?: string[];
}
/** 上下分栏图；标题自带色标，替代图例。 */
function stackOpt(dates: string[], panes: Pane[], units: Record<string, string>, st: PanelState, extra?: (t: string) => string): any {
  const mob = narrow(), n = panes.length;
  const left = panes.some((p) => p.rows && p.rows.length > 5) ? 82 : 58;
  const top = mob ? 9 : 7, bot = mob ? 8 : 13, gap = (n > 3 ? 5.5 : 7.5) + (mob ? 3 : 0);
  const sum = panes.reduce((s, p) => s + (p.h || 1), 0);
  const room = 100 - top - bot - gap * (n - 1);
  let y = top;
  const o: any = { animation: false, title: [], grid: [], xAxis: [], yAxis: [], series: [], axisPointer: { link: [{ xAxisIndex: "all" }] } };
  panes.forEach((p, i) => {
    const h = (room * (p.h || 1)) / sum;
    const rich: Record<string, any> = {};
    let text = p.t;
    if (p.s.length > 1 && !p.rows) {
      text += "  " + p.s.filter((s) => s.type !== "custom").map((s, k) => {
        rich["c" + k] = { color: s.itemStyle.color, fontWeight: "bold" };
        return `{c${k}|━} ${s.name}`;
      }).join("  ");
    }
    o.title.push({ text, left: mob ? 8 : left, top: Math.max(0, y - (n > 3 ? 4.2 : 5) - (mob ? 2.8 : 0)) + "%", textStyle: { color: cssVar("--ink2"), fontSize: 11, fontWeight: "normal", rich } });
    o.grid.push({ left: mob ? (left > 58 ? 70 : 44) : left, right: mob ? 10 : 24, top: y + "%", height: h + "%" });
    const x = Object.assign(timeAxis(), { gridIndex: i, min: dates[0], max: dates[dates.length - 1], axisTick: { show: i === n - 1 } });
    x.axisLabel = { ...x.axisLabel, show: i === n - 1, hideOverlap: true };
    o.xAxis.push(x);
    const axis = p.rows
      ? { type: "category", data: p.rows, inverse: true, axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: cssVar("--ink2"), fontSize: 10, interval: 0 }, splitLine: { show: false } }
      : valAxis("", { splitNumber: n > 3 ? 2 : 3, ...p.y });
    o.yAxis.push(Object.assign(axis, { gridIndex: i }));
    p.s.forEach((s) => o.series.push(Object.assign(s, { xAxisIndex: i, yAxisIndex: i })));
    y += h + gap;
  });
  o.tooltip = baseTooltip((ps: any[]) => {
    const t = ps.length ? tipDate(ps[0]) : "";
    const seen: Record<string, 1> = {};
    let html = "<b>" + esc(t) + "</b>";
    ps.forEach((p) => {
      if (!(p.seriesName in units) || seen[p.seriesName] || !p.value || p.value[1] == null) return;
      seen[p.seriesName] = 1;
      html += "<br/>" + p.marker + " " + esc(p.seriesName) + "：<b>" + (+p.value[1]).toLocaleString("zh-CN", { maximumFractionDigits: 3 }) + "</b>" + units[p.seriesName];
    });
    return html + (extra ? extra(t) : "");
  });
  o.dataZoom = zoomCfg(panes.map((_, i) => i));
  return applyZoomStart(o, dates, st.start);
}

const logY = () => ({
  type: "log", logBase: 2,
  min: (v: any) => Math.floor((v.min * 0.95) / 100) * 100,
  max: (v: any) => Math.ceil((v.max * 1.05) / 100) * 100,
  axisLabel: { color: cssVar("--ink2"), fontSize: 11, formatter: (v: number) => (v >= 1000 ? +(v / 1000).toFixed(1) + "k" : v) },
});

/** p1：估值分走势（上栏万得全A，下栏 0–100 的估值分）。 */
function positionOption(d: Legacy, st: PanelState): any {
  const P = d.system?.position, A = d.anchor;
  if (!P?.dates?.length || !A) return null;
  let i = 0;
  while (i < A.dates.length - 1 && A.dates[i] < P.dates[0]) i++;
  const ds: string[] = A.dates.slice(i);
  return stackOpt(ds, [
    { t: "万得全A（对数轴）", h: 1.2, y: logY(), s: [kLine("万得全A", ds, A.close.slice(i), "--s-close")] },
    { t: "估值分 = 参考仓位 %（越高越便宜）", h: 1, y: { min: 0, max: 100, interval: 20 }, s: [kLine("估值分", P.dates, P.hist, "--c1", { markLine: kMark([{ y: 80, n: "80 很便宜" }, { y: 20, n: "20 很贵" }]) })] },
  ], { "万得全A": "", "估值分": "" }, st);
}

export function buildChipOption(id: string, d: Legacy, st: PanelState): any {
  if (id === "p1") return positionOption(d, st);
  const K = d.chips, O = d.overseas, R = d.regime;
  if (!K) return null;
  const M = K.monthly, D = K.daily, md: string[] = M.dates, A = d.anchor;
  const all = (from: string) => {
    let i = 0;
    while (i < md.length && md[i] < from) i++;
    return kLine("万得全A", md.slice(i), M.close.slice(i), "--s-close");
  };
  const cut = (from: string) => md.filter((t) => t >= from);
  const zero = { markLine: kMark([{ y: 0 }]) };

  if (id === "k1") {
    if (!A) return null;
    const S = K.stage, cyc = st.ymode || "all";
    const lab = K.labels.filter((L: any) => cyc === "all" || L.cycle === cyc);
    if (!lab.length) return null;
    const lastA: string = A.dates[A.dates.length - 1];
    const eng = S.dates.map((_: string, i: number) => {
      let best: string | null = null, v = -1;
      STAGE_KEYS.forEach((k) => { const x = S.hist[k][i]; if (x != null && x > v) { v = x; best = k; } });
      return best;
    });
    const rows: Run[] = K.labels.map((L: any): Run => [L.start, L.end || lastA, 0, stageColor(L.stage, 0.6), L.stage])
      .concat(runsOf(S.dates, eng, 1, (k) => (k ? stageColor(k, 0.6) : null), (k) => k));
    const end: string = lab[lab.length - 1].end || lastA;
    const from = cyc === "all" ? startValueOf(A.dates, st.start) || A.dates[0] : lab[0].start;
    const o = stackOpt(A.dates, [
      { t: "万得全A（对数轴）· 底色为标注阶段", h: 4, y: logY(), s: [kLine("万得全A", A.dates, A.close, "--s-close", { markArea: stageMarkArea(lab, end, from) })] },
      { t: "标注 与 引擎首选 对照", h: 1, rows: ["标注", "引擎"], s: [kStrip("s", rows)] },
    ], { "万得全A": "" }, st, (t) => {
      let L: any = null;
      K.labels.forEach((x: any) => { if (t > x.start && (!x.end || t <= x.end)) L = x; });
      return L ? "<br/>标注：第 " + L.stage + " 段 " + esc(S.info[L.stage][0]) + (L.ok ? "" : "（待确认）") + '<div style="max-width:260px;white-space:normal">' + esc(L.why) + "</div>" : "";
    });
    if (cyc !== "all") {
      o.dataZoom.forEach((z: any) => { z.startValue = lab[0].start; z.endValue = end; });
      const w = A.close.filter((v: any, i: number) => v != null && A.dates[i] >= lab[0].start && A.dates[i] <= end);
      o.yAxis[0].min = Math.floor((Math.min(...w) * 0.95) / 100) * 100;
      o.yAxis[0].max = Math.ceil((Math.max(...w) * 1.08) / 100) * 100;
    }
    return o;
  }
  if (id === "k2") {
    const F = K.factors;
    const col = (v: number) => (v ? hexA(cssVar(v > 0 ? "--c1" : "--c2"), 0.7) : null);
    const tx = (v: number) => (v > 0 ? "好" : "坏");
    let runs: Run[] = [];
    ["erp", "liq", "prof"].forEach((k, i) => {
      F.compare.forEach((c: any) => { if (c.end > md[0] && c[k][0]) runs.push([c.start < md[0] ? md[0] : c.start, c.end, i * 2, col(c[k][0])!, tx(c[k][0])]); });
      runs = runs.concat(runsOf(F.dates, F[k], i * 2 + 1, col, tx));
    });
    return stackOpt(md, [
      { t: "万得全A（对数轴）", h: 1, y: logY(), s: [all(md[0])] },
      { t: "红=好，蓝=坏，空白=数据不足", h: 1.15, rows: ["ERP·PPT", "ERP·引擎", "流动性·PPT", "流动性·引擎", "盈利·PPT", "盈利·引擎"], s: [kStrip("s", runs)] },
    ], { "万得全A": "" }, st, (t) => {
      const i = F.dates.indexOf(t);
      const w = (v: number) => (v ? tx(v) : "-");
      return i < 0 ? "" : `<br/>引擎：ERP ${w(F.erp[i])} · 流动性 ${w(F.liq[i])} · 盈利 ${w(F.prof[i])}`;
    });
  }
  if (id === "k4") return stackOpt(md, [
    { t: "万得全A", s: [all(md[0])] },
    { t: "M1−M2 剪刀差 %", s: [kLine("M1−M2", md, M.sc, "--c1", { markLine: kMark([{ y: 0 }, { x: "2024-01-31", n: "M1 新口径" }]) })] },
    { t: "社融存量同比 %", s: [kLine("社融同比", md, M.sf, "--c2", { markLine: kMark([{ x: "2017-01-31", n: "口径变化" }]) })] },
  ], { "万得全A": "", "M1−M2": "%", "社融同比": "%" }, st);
  if (id === "k5") return stackOpt(md, [
    { t: "准备金 %", s: [kLine("超储率", md, M.res, "--c1", { connectNulls: true }), kLine("商业银行超额备付金率", md, M.exc, "--c3", { connectNulls: true })] },
    { t: "利率 %", s: [kLine("DR007（20日均）", D.dates, D.dr007, "--c1"), kLine("中国10Y国债", D.dates, D.cn10, "--c2")] },
    { t: "万得全A", s: [all(md[0])] },
  ], { "超储率": "%", "商业银行超额备付金率": "%", "DR007（20日均）": "%", "中国10Y国债": "%", "万得全A": "" }, st);
  if (id === "k6") return stackOpt(cut("2012-10-01"), [
    { t: "万得全A", s: [all("2012-10-01")] },
    { t: "两融余额 亿元", s: [kLine("两融余额", D.dates, D.margin, "--c1")] },
    { t: "新成立偏股基金 亿份/月", s: [kBar("新成立偏股基金", md, M.fund, "--c2")] },
  ], { "万得全A": "", "两融余额": " 亿元", "新成立偏股基金": " 亿份" }, st);
  if (id === "k7") return stackOpt(md, [
    { t: "万得全A", s: [all(md[0])] },
    { t: "沪市A股新增开户 万户/月", s: [kBar("新增开户", md, M.acct, "--c1")] },
    { t: "住户存款 ÷ A股总市值 倍", s: [kLine("存款/市值", md, M.depr, "--c2")] },
  ], { "万得全A": "", "新增开户": " 万户", "存款/市值": " 倍" }, st);
  if (id === "k8") return stackOpt(cut("2009-01-01"), [
    { t: "万得全A", s: [all("2009-01-01")] },
    { t: "高管净增减持 亿元/月（负=净减持）", s: [kBar("高管净增减持", md, M.ins)] },
    { t: "IPO 首发金额 亿元/月", s: [kBar("IPO首发", md, M.ipo, "--c3")] },
  ], { "万得全A": "", "高管净增减持": " 亿元", "IPO首发": " 亿元" }, st);
  if (id === "k9") {
    const marks = md.flatMap((t, i) => (M.diverge[i] ? [{ coord: [t, M.close[i]] }] : []));
    const line = all(md[0]);
    line.markPoint = { silent: true, symbol: "triangle", symbolSize: 9, symbolRotate: 180, symbolOffset: [0, -9], label: { show: false }, itemStyle: { color: cssVar("--c3") }, data: marks };
    return stackOpt(md, [
      { t: "万得全A · 黄三角=价格处12月高位而成交额比高点低20%以上", s: [line] },
      { t: "推动效率 = 3个月涨跌幅 ÷ 3个月换手率", s: [kBar("推动效率", md, M.eff3)] },
      { t: "月换手率 %", s: [kLine("月换手率", md, M.turn, "--c2")] },
    ], { "万得全A": "", "推动效率": "", "月换手率": "%" }, st);
  }
  if (id === "k10") return stackOpt(md, [
    { t: "BCI 企业利润前瞻指数（50 为荣枯线）", s: [kLine("利润前瞻", md, M.bci, "--c1", { markLine: kMark([{ y: 50 }]) })] },
    { t: "PPI 当月同比 %", s: [kLine("PPI同比", md, M.ppi, "--c2", zero)] },
    { t: "万得全A", s: [all(md[0])] },
  ], { "利润前瞻": "", "PPI同比": "%", "万得全A": "" }, st);
  if (id === "k12") {
    const N = K.nature;
    if (!N || !A) return null;
    const P: string[] = N.periods;
    const units: Record<string, string> = { "万得全A": "" };
    let w0 = 0;
    while (w0 < A.dates.length - 1 && A.dates[w0] < P[0]) w0++;
    const span: string[] = A.dates.slice(w0);
    const panes: Pane[] = [{ t: "万得全A", s: [kLine("万得全A", span, A.close.slice(w0), "--s-close")] }];
    ["保险", "公募", "ETF", "外资"].filter((c) => N.cats[c]).forEach((c) => {
      units[c] = "%";
      panes.push({ t: `${c} 净增持扩散度 %（固定样本 ${N.cats[c].n} 家）`, s: [kBar(c, P, N.cats[c].diff)] });
    });
    return stackOpt(span, panes, units, st);
  }
  if (id === "f4") {
    if (!R?.crowd) return null;
    const cp: string[] = R.crowd_p, G = Object.keys(GROUP_VAR).filter((g) => g !== "其他" && R.crowd["公募"][g]);
    const units: Record<string, string> = {};
    const pane = (c: string): Pane => ({
      t: c + " 重仓家数占比 %",
      s: G.map((g) => { units[g] = "%"; return kLine(g, cp, R.crowd[c][g].share, GROUP_VAR[g], { symbol: "circle", symbolSize: 5, showSymbol: true }); }),
    });
    const o = stackOpt(cp, [pane("公募"), pane("ETF")], units, st);
    o.tooltip = baseTooltip((ps: any[]) => {
      const t = ps.length ? tipDate(ps[0]) : "", i = cp.indexOf(t);
      let html = "<b>" + esc(t) + "</b>";
      if (i < 0) return html;
      ["公募", "ETF"].forEach((c) => {
        html += "<br/>" + c + "：";
        G.forEach((g) => { const x = R.crowd[c][g]; html += `<br/>\u3000${g} <b>${x.share[i]}%</b>` + (x.diff[i] == null ? "" : `（扩散度 ${f2s(x.diff[i])}%）`); });
      });
      return html;
    });
    return o;
  }

  if (!O) return null;
  if (id === "k14") return stackOpt(O.dates, [
    { t: "中美10Y利差（美−中）%", s: [kLine("中美利差", O.dates, O.spread, "--c2")] },
    { t: "美元兑人民币中间价（向下=人民币升值）", s: [kLine("美元兑人民币", O.dates, O.fx, "--s-close")] },
    { t: "持汇综合收益 %（>0 倾向持汇，<0 加快结汇）", s: [kLine("持汇综合收益", O.dates, O.carry, "--c1", zero)] },
  ], { "中美利差": "%", "美元兑人民币": "", "持汇综合收益": "%" }, st);
  if (id === "k15") return stackOpt(O.m_dates, [
    { t: "6个月净结汇率 %（结售汇顺差 ÷ 货物贸易结汇金额）", s: [kLine("净结汇率", O.m_dates, O.settle, "--c1")] },
    { t: "外汇占款月变动 亿元", s: [kBar("外汇占款变动", O.m_dates, O.fxr)] },
    { t: "万得全A", s: [all("2015-01-01")] },
  ], { "净结汇率": "%", "外汇占款变动": " 亿元", "万得全A": "" }, st);
  if (id === "k16") return stackOpt(O.us_dates, [
    { t: "纳斯达克综合指数（对数轴）", y: logY(), s: [kLine("纳指", O.us_dates, O.nq, "--s-close")] },
    { t: "美债10Y %", s: [kLine("美债10Y", O.us_dates, O.us_y, "--c2")] },
    { t: "滚动相关（纳指涨跌幅 与 美债收益率变动）", s: [kLine("60日", O.us_dates, O.c60, "--neutral", { lineStyle: { color: cssVar("--neutral"), width: 1 } }), kLine("252日", O.us_dates, O.c252, "--c1", zero)] },
  ], { "纳指": "", "美债10Y": "%", "60日": "", "252日": "" }, st);
  if (id === "k17") {
    const colors = ["--neutral", "--c2", "--c1"];
    return {
      animation: false, grid: { left: 58, right: 70, top: 60, bottom: 44 },
      tooltip: baseTooltip((ps: any[]) => "<b>距美债高点 " + ps[0].value[0] + " 个交易日</b>" + ps.map((p) => "<br/>" + p.marker + " " + esc(p.seriesName) + "：<b>" + p.value[1] + "</b>").join("")),
      xAxis: { type: "value", min: -250, max: 250, name: "交易日", nameLocation: "middle", nameGap: 26, nameTextStyle: { color: cssVar("--ink2") }, axisLabel: { color: cssVar("--ink2"), fontSize: 11 }, axisLine: { lineStyle: { color: cssVar("--line2") } }, splitLine: { show: false } },
      yAxis: valAxis(""),
      series: O.peaks.map((p: any, i: number) => {
        const c = cssVar(colors[i % 3]);
        return {
          name: `${p.name}（${p.date}，${p.y}%）`, type: "line", symbol: "none", data: p.v.map((v: number, k: number) => [p.x0 + k, v]),
          itemStyle: { color: c }, lineStyle: { color: c, width: i === 2 ? 2.4 : 1.6 }, endLabel: { show: true, formatter: p.name, color: cssVar("--ink"), fontSize: 11 },
          markLine: i ? undefined : { silent: true, symbol: "none", label: { formatter: "美债见顶", color: cssVar("--ink2"), fontSize: 10 }, data: [{ xAxis: 0, lineStyle: { color: cssVar("--ink2"), type: "dashed" } }] },
        };
      }),
      legend: { top: 2, left: "center", itemWidth: 14, textStyle: { color: cssVar("--ink2"), fontSize: 11 }, type: narrow() ? "scroll" : "plain" },
    };
  }

  if (!R) return null;
  if (id === "f1") {
    const Q: any[] = R.quarters;
    const runs: Run[] = [];
    Q.forEach((q, i) => {
      const a: string = i ? Q[i - 1].q : "2015-03-31";
      q.top.forEach((t: any, k: number) => runs.push([a, q.q, k + 1, hexA(cssVar(GROUP_VAR[t[1]] || "--neutral"), 0.5), t[0]]));
      runs.push([a, q.q, 0, q.line ? cssVar(GROUP_VAR[q.line]) : "transparent", ""]);
    });
    const dates: string[] = R.dates;
    let i0 = 0;
    while (i0 < dates.length - 1 && dates[i0] < "2015-03-31") i0++;
    return stackOpt(dates.slice(i0), [
      { t: "近两季超额收益前五行业（首行色条=判为明确主线）", h: 1.5, rows: ["主线", "1", "2", "3", "4", "5"], s: [kStrip("s", runs)] },
      { t: "国证成长 ÷ 国证价值（2015年初=1）", h: 1, s: [kLine("成长/价值", dates.slice(i0), R.gv.slice(i0), "--s-close"), kLine("MA242", dates.slice(i0), R.gv_ma.slice(i0), "--c1", { lineStyle: { color: cssVar("--c1"), width: 1.2, type: "dashed" } })] },
    ], { "成长/价值": "", "MA242": "" }, st, (t) => {
      const q = Q.find((x) => t <= x.q);
      return q ? `<br/><b>${esc(q.q.slice(0, 7))} 季末</b>：${q.line ? "主线 " + esc(q.line) : "无明确主线"}` + q.top.map((x: any, k: number) => `<br/>${k + 1}. ${esc(x[0])} ${f2s(x[2])}%`).join("") : "";
    });
  }
  if (id === "f2") {
    const turns = R.labels.filter((x: any) => x.kind === "美元拐点").map((x: any, i: number) => ({ x: x.start, n: "①②③④⑤".charAt(i) }));
    const bare = turns.map((x: any) => ({ x: x.x }));
    return stackOpt(R.dates, [
      { t: "成长 ÷ 价值 · ①–⑤ 为美元拐点", s: [kLine("成长/价值", R.dates, R.gv, "--c1", { markLine: kMark(turns) })] },
      { t: "美债10Y %（成长的锚）", s: [kLine("美债10Y", O.dates, O.us10, "--c2", { markLine: kMark(bare) })] },
      { t: "美元指数（成长的锚）", s: [kLine("美元指数", O.dates, O.dxy, "--c2", { markLine: kMark(bare) })] },
      { t: "中证红利全收益 ÷ 万得全A（2015年初=1）", s: [kLine("红利/全A", R.div_dates, R.div_ra, "--c1")] },
      { t: "中国10Y %（红利的锚）", s: [kLine("中国10Y", R.div_dates, R.cn10, "--c2")] },
    ], { "成长/价值": "", "美债10Y": "%", "美元指数": "", "红利/全A": "", "中国10Y": "%" }, st);
  }
  return null;
}
