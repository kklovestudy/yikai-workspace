/* eslint-disable @typescript-eslint/no-explicit-any */
// 看板图表的 ECharts 配置：从旧看板 A股看板.html（2026-12-18 版）的 option 构建函数逐个移植，
// 参考线、阈值、配色角色、双轴与逆向刻度都保持原样（口径以 engine.py 为准，技术设计 6.2）。
// 与旧版的差别：状态（起点、纵轴口径、归一化基准、前移月数）由调用方按面板传入；配色从工作台主题取。
import { tip } from "../lib/chartStyle";
import type { Legacy } from "./legacy";

export interface PanelState {
  start: string;
  ymode?: string;
  normBase?: string | null;
  lead?: number | null;
  /** m1 的八段底色开关 */
  band?: boolean;
}

// ---------------------------------------------------------------- 配色
// 旧看板的两套皮肤（日间纸墨 / 夜间深炭），纸色、正文色、网格色改用工作台主题变量
const SKIN: Record<"light" | "dark", Record<string, string>> = {
  light: {
    "--c1": "#B93226", "--c2": "#2E7BD0", "--c3": "#C48A00", "--c4": "#6B3FA0",
    "--accent": "#C0392B", "--good": "#1E8449", "--warn": "#B7791F",
    "--s-close": "#1F2421", "--s-ma": "#C0392B", "--s-rsid": "#1F2421", "--s-rsiw": "#1F2421", "--s-fund": "#1F2421", "--s-roll": "#C0392B",
    "--s-lnp": "#1F2421", "--s-lnema": "#C0392B", "--devbar-rgb": "110,110,105",
    "--v-value": "#C0392B", "--v-growth": "#1F2421", "--v-micro": "#D98880",
    "--ch-mean": "#C0392B", "--ch-s1": "#8A8A84",
    "--band": "rgba(26,26,26,.07)", "--zone-red": "rgba(192,57,43,.10)", "--zone-green": "rgba(30,132,73,.12)",
    "--hog-cpi": "#2A7B6F", "--hog-sow": "#C0392B", "--contrast": "#255C99", "--third": "#2A7B6F", "--neutral": "#9A9A92",
  },
  dark: {
    "--c1": "#D8432F", "--c2": "#3377CC", "--c3": "#BE9A10", "--c4": "#A884F0",
    "--accent": "#E74C3C", "--good": "#27AE60", "--warn": "#D4A017",
    "--s-close": "#E8E8E4", "--s-ma": "#E74C3C", "--s-rsid": "#E8E8E4", "--s-rsiw": "#E8E8E4", "--s-fund": "#E8E8E4", "--s-roll": "#E74C3C",
    "--s-lnp": "#E8E8E4", "--s-lnema": "#E74C3C", "--devbar-rgb": "160,162,156",
    "--v-value": "#E74C3C", "--v-growth": "#E8E8E4", "--v-micro": "#E6A29C",
    "--ch-mean": "#E74C3C", "--ch-s1": "#9A9A92",
    "--band": "rgba(232,232,228,.08)", "--zone-red": "rgba(231,76,60,.16)", "--zone-green": "rgba(39,174,96,.18)",
    "--hog-cpi": "#4E9B8E", "--hog-sow": "#E74C3C", "--contrast": "#6FA8DC", "--third": "#4E9B8E", "--neutral": "#9A9A92",
  },
};
const FROM_THEME: Record<string, string> = { "--card": "--panel", "--ink": "--ink", "--ink2": "--soft", "--line2": "--line", "--grid": "--line" };

let skin: Record<string, string> = SKIN.light;
export function setSkin(dark: boolean): void {
  skin = SKIN[dark ? "dark" : "light"];
}
export function cssVar(name: string): string {
  if (FROM_THEME[name]) return getComputedStyle(document.documentElement).getPropertyValue(FROM_THEME[name]).trim();
  return skin[name] ?? "#888";
}
export function hexA(hex: string, a: number): string {
  let h = String(hex || "").replace("#", "");
  if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
  const n = parseInt(h, 16);
  if (!isFinite(n)) return hex;
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

// ---------------------------------------------------------------- 工具
export function esc(s: unknown): string {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c] as string);
}
export function f2(v: any): string {
  return v == null ? "-" : (+v).toFixed(2);
}
export function f2s(v: any): string {
  return v == null ? "-" : (+v > 0 ? "+" : "") + (+v).toFixed(2);
}
export function lastNotNull(arr: any[]): { v: any; i: number } {
  for (let i = arr.length - 1; i >= 0; i--) if (arr[i] != null) return { v: arr[i], i };
  return { v: null, i: -1 };
}
function seriesPoints(s: any, dates: string[] | null): any[] | null {
  if (!s) return null;
  if (s.points) return s.points;
  if (s.values != null && dates) return dates.map((t, k) => [t, s.values[k]]);
  return null;
}
function locDate(d: Date): string {
  const p = (x: number) => (x < 10 ? "0" : "") + x;
  return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate());
}
const pad2 = (x: number) => (x < 10 ? "0" : "") + x;
function fmtYYMM(v: any): string {
  const d = new Date(v);
  return pad2(d.getFullYear() % 100) + "." + pad2(d.getMonth() + 1);
}
function fmtYYMMDD(v: any): string {
  const d = new Date(v);
  return pad2(d.getFullYear() % 100) + "." + pad2(d.getMonth() + 1) + "." + pad2(d.getDate());
}
function normSeries(s: any, span: string[], baseDate: string | null): any[] | null {
  const pts = seriesPoints(s, span);
  if (!pts) return null;
  let base: number | null = null;
  let bi = -1;
  for (let i = 0; i < pts.length; i++) {
    if (pts[i][1] == null) continue;
    if (baseDate == null || String(pts[i][0]).slice(0, 10) >= baseDate) { base = pts[i][1]; bi = i; break; }
  }
  if (base == null) for (let i = 0; i < pts.length; i++) if (pts[i][1] != null) { base = pts[i][1]; bi = i; break; }
  if (base == null || bi < 0) return pts;
  const out = [];
  for (let j = bi; j < pts.length; j++) out.push([pts[j][0], pts[j][1] == null ? null : +((pts[j][1] / base) * 100).toFixed(2)]);
  return out;
}
export function startValueOf(dates: string[], mode: string): string | null {
  if (mode === "all" || !dates.length) return null;
  const days = ({ "10y": 3652.5, "5y": 1826, "3y": 1095.75, "1y": 365, "6m": 183, "3m": 91, "1m": 30, "1w": 7 } as Record<string, number>)[mode];
  if (!days) return null;
  const t = new Date(dates[dates.length - 1]).getTime() - days * 864e5;
  for (const d of dates) if (new Date(d).getTime() >= t) return d;
  return dates[0];
}
export function baseTooltip(fmt: (p: any) => string) {
  return {
    ...tip(), trigger: "axis", axisPointer: { type: "line", label: { show: false } }, formatter: fmt,
  };
}
export function tipDate(p0: any): string {
  const v = p0.value;
  if (v && typeof v[0] === "string") return v[0].slice(0, 10);
  const av = p0.axisValue;
  if (av == null) return "";
  if (av instanceof Date) return locDate(av);
  const n = +av;
  if (!isFinite(n)) return String(av).slice(0, 10);
  return locDate(new Date(n > 1e11 ? n : n * 1000));
}
/** 浮卡一行：左边名称，右边数字对齐。 */
function tipRow(p: any, value: string): string {
  return `<div class="tip-row"><span>${p.marker} ${esc(p.seriesName)}</span><b>${value}</b></div>`;
}
function dateFmt(params: any[], names: string[] | null, unit?: string): string {
  let html = "<b>" + esc(params.length ? tipDate(params[0]) : "") + "</b>";
  params.forEach((p) => {
    if (names && names.indexOf(p.seriesName) < 0) return;
    if (p.value == null || (p.value.length && p.value[1] == null)) return;
    const v = p.value.length ? p.value[1] : p.value;
    html += tipRow(p, f2(v) + (unit || ""));
  });
  return html;
}
function dateFmtUnits(params: any[], unitMap: Record<string, string>): string {
  let html = "<b>" + esc(params.length ? tipDate(params[0]) : "") + "</b>";
  params.forEach((p) => {
    if (!(p.seriesName in unitMap)) return;
    if (p.value == null || (p.value.length && p.value[1] == null)) return;
    const v = p.value.length ? p.value[1] : p.value;
    html += tipRow(p, f2(v) + (unitMap[p.seriesName] || ""));
  });
  return html;
}
export function zoomCfg(xi?: number | number[]): any[] {
  return [
    { type: "inside", xAxisIndex: xi == null ? 0 : xi, filterMode: "none" },
    {
      type: "slider", xAxisIndex: xi == null ? 0 : xi, height: 18, bottom: 6, filterMode: "none",
      borderColor: cssVar("--line2"), backgroundColor: "transparent", fillerColor: "rgba(120,120,115,0.15)",
      handleStyle: { color: cssVar("--ink") }, moveHandleStyle: { color: cssVar("--ink") },
      dataBackground: { lineStyle: { color: cssVar("--line2") }, areaStyle: { color: "rgba(120,120,115,0.08)" } },
      textStyle: { color: cssVar("--ink2"), fontSize: 10 },
    },
  ];
}
export function timeAxis(): any {
  return { type: "time", axisLine: { lineStyle: { color: cssVar("--line2") } }, axisLabel: { color: cssVar("--ink2"), fontSize: 11 }, splitLine: { show: false } };
}
export function valAxis(name?: string, opt?: any): any {
  const a: any = {
    type: "value", name: name || "", scale: true,
    nameTextStyle: { color: cssVar("--ink2") },
    axisLabel: { color: cssVar("--ink2"), fontSize: 11, formatter: (v: number) => (Math.abs(v) >= 10000 ? v / 1000 + "k" : v) },
    splitLine: { lineStyle: { color: cssVar("--grid"), type: "dashed" } }, axisLine: { show: false }, axisTick: { show: false },
  };
  if (opt) Object.assign(a, opt);
  return a;
}
function areaRuns(dates: string[], values: any[], test: (v: number) => boolean): any[] {
  const runs: any[] = [];
  let start = -1;
  for (let i = 0; i < values.length; i++) {
    const hit = values[i] != null && test(values[i]);
    if (hit && start < 0) start = i;
    if ((!hit || i === values.length - 1) && start >= 0) {
      const end = hit && i === values.length - 1 ? i : i - 1;
      runs.push([{ xAxis: dates[start] }, { xAxis: dates[end] }]);
      start = -1;
    }
  }
  return runs;
}
export function applyZoomStart(opt: any, dates: string[], mode: string): any {
  const sv = startValueOf(dates, mode);
  if (sv) opt.dataZoom.forEach((z: any) => { z.startValue = sv; z.endValue = dates[dates.length - 1]; });
  return opt;
}
export const legendText = () => ({ color: cssVar("--ink2"), fontSize: 11 });

// ---------------------------------------------------------------- 牛熊八段（m1 底色和筹码分页共用）
export const STAGE_KEYS = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII"];
/** 升估值 I–IV 用 --c1，杀估值 V–VIII 用 --c2，越靠后越深。 */
export function stageColor(k: string, a?: number): string {
  const i = STAGE_KEYS.indexOf(k);
  return hexA(cssVar(i < 4 ? "--c1" : "--c2"), a ?? [0.16, 0.26, 0.38, 0.55][i % 4]);
}
export function stageMarkArea(labels: any[], lastD: string, fromD: string): any {
  // 视窗内占比过窄的阶段不写字，避免挤在一起
  const span = new Date(lastD).getTime() - new Date(fromD).getTime();
  const min = window.innerWidth <= 768 ? 0.05 : 0.022;
  const wide = (L: any) => (new Date(L.end || lastD).getTime() - new Date(L.start).getTime()) / span > min;
  return { silent: true, label: { show: true, position: "insideTop", color: cssVar("--ink"), fontSize: 10 },
    data: labels.map((L) => [{ name: wide(L) ? L.stage : "", xAxis: L.start, itemStyle: { color: stageColor(L.stage) } }, { xAxis: L.end || lastD }]) };
}

// ---------------------------------------------------------------- 总览：五年之锚、RSI、偏股基金
function optM1(d: Legacy, st: PanelState): any {
  const a = d.anchor;
  const mode = st.ymode || "price";
  let yAxis: any;
  let series: any[];
  if (mode === "pct") {
    const dev = a.close.map((c: any, i: number) => (c == null || a.ma1250[i] == null ? null : +((c / a.ma1250[i] - 1) * 100).toFixed(2)));
    yAxis = valAxis("相对锚 %");
    series = [
      { name: "偏离锚 %", type: "line", data: a.dates.map((t: string, i: number) => [t, dev[i]]), symbol: "none", itemStyle: { color: cssVar("--s-close") }, lineStyle: { color: cssVar("--s-close"), width: 1.5 }, z: 5,
        markArea: { silent: true, itemStyle: { color: cssVar("--band") }, data: [[{ yAxis: -20 }, { yAxis: 20 }]] } },
      { name: "锚 (=0)", type: "line", data: a.dates.map((t: string) => [t, 0]), symbol: "none", itemStyle: { color: cssVar("--s-ma") }, lineStyle: { color: cssVar("--s-ma"), width: 1.2, type: "dashed" }, z: 4 },
    ];
  } else {
    yAxis = valAxis("指数点位", mode === "log" ? { type: "log", logBase: 10 } : {});
    let env: any[];
    if (mode === "log") {
      env = [{
        name: "包络带", type: "custom", silent: true, z: 1, clip: true,
        renderItem: (params: any, api: any) => {
          const i = params.dataIndex;
          if (i >= a.dates.length - 1) return null;
          const u0 = a.upper[i], l0 = a.lower[i], u1 = a.upper[i + 1], l1 = a.lower[i + 1];
          if (u0 == null || l0 == null || u1 == null || l1 == null) return null;
          const pts = [api.coord([a.dates[i], u0]), api.coord([a.dates[i + 1], u1]), api.coord([a.dates[i + 1], l1]), api.coord([a.dates[i], l0])];
          return { type: "polygon", shape: { points: pts }, style: { fill: cssVar("--band"), stroke: "none" } };
        },
        data: a.dates.map((t: string) => [t, 0]), encode: { x: 0 },
      }];
    } else {
      env = [
        { name: "包络带", type: "line", data: a.dates.map((t: string, i: number) => [t, a.lower[i]]), stack: "env", symbol: "none", lineStyle: { opacity: 0 }, areaStyle: { color: "transparent" }, silent: true },
        { name: "包络带宽", type: "line", data: a.dates.map((t: string, i: number) => [t, a.upper[i] == null || a.lower[i] == null ? null : +(a.upper[i] - a.lower[i]).toFixed(2)]), stack: "env", symbol: "none", lineStyle: { opacity: 0 }, areaStyle: { color: cssVar("--band") }, silent: true },
      ];
    }
    series = env.concat([
      { name: "上轨 (+20%)", type: "line", data: a.dates.map((t: string, i: number) => [t, a.upper[i]]), symbol: "none", itemStyle: { color: cssVar("--ink2") }, lineStyle: { color: cssVar("--ink2"), width: 1, type: "dotted" } },
      { name: "下轨 (−20%)", type: "line", data: a.dates.map((t: string, i: number) => [t, a.lower[i]]), symbol: "none", itemStyle: { color: cssVar("--ink2") }, lineStyle: { color: cssVar("--ink2"), width: 1, type: "dotted" } },
      { name: "5年之锚 (MA1250)", type: "line", data: a.dates.map((t: string, i: number) => [t, a.ma1250[i]]), symbol: "none", itemStyle: { color: cssVar("--s-ma") }, lineStyle: { color: cssVar("--s-ma"), width: 1.6, type: "dashed" }, z: 4 },
      { name: "万得全A收盘", type: "line", data: a.dates.map((t: string, i: number) => [t, a.close[i]]), symbol: "none", itemStyle: { color: cssVar("--s-close") }, lineStyle: { color: cssVar("--s-close"), width: 1.6 }, z: 5 },
    ]);
  }
  const names = mode === "pct" ? ["偏离锚 %", "锚 (=0)"] : ["万得全A收盘", "5年之锚 (MA1250)", "上轨 (+20%)", "下轨 (−20%)"];
  if (st.band && d.chips) {
    const host = series.find((x) => x.name === (mode === "pct" ? "偏离锚 %" : "万得全A收盘"));
    if (host) host.markArea = stageMarkArea(d.chips.labels, a.dates[a.dates.length - 1], startValueOf(a.dates, st.start) || a.dates[0]);
  }
  return applyZoomStart({
    animation: false, grid: { left: 58, right: 18, top: 34, bottom: 52 },
    legend: { top: 2, right: 4, textStyle: legendText(), itemWidth: 14, data: names },
    tooltip: baseTooltip((p) => dateFmt(p, names, mode === "pct" ? "%" : "")),
    xAxis: timeAxis(), yAxis, dataZoom: zoomCfg(), series,
  }, a.dates, st.start);
}

function rsiOpt(d: Legacy, which: "d" | "w", st: PanelState): any {
  const src = which === "d" ? d.rsi_d : d.rsi_w;
  const nm = which === "d" ? "日线RSI 14" : "周线RSI 14";
  const c = which === "d" ? cssVar("--s-rsid") : cssVar("--s-rsiw");
  return applyZoomStart({
    animation: false, grid: { left: 46, right: 18, top: 30, bottom: 52 },
    legend: { top: 2, right: 4, textStyle: legendText(), data: [nm, "70 牛市区间", "30 熊市区间"] },
    tooltip: baseTooltip((p) => dateFmt(p, [nm])),
    xAxis: timeAxis(), yAxis: valAxis("RSI", { min: 0, max: 100 }), dataZoom: zoomCfg(),
    series: [
      { name: "牛市基底", type: "line", data: src.dates.map((t: string) => [t, 70]), symbol: "none", lineStyle: { opacity: 0 }, stack: "zr", areaStyle: { color: "transparent" }, silent: true },
      { name: "70 牛市区间", type: "line", data: src.dates.map((t: string) => [t, 30]), symbol: "none", lineStyle: { opacity: 0 }, stack: "zr", areaStyle: { color: cssVar("--zone-red") }, itemStyle: { color: cssVar("--zone-red") }, silent: true },
      { name: "熊市基底", type: "line", data: src.dates.map((t: string) => [t, 0]), symbol: "none", lineStyle: { opacity: 0 }, stack: "zg", areaStyle: { color: "transparent" }, silent: true },
      { name: "30 熊市区间", type: "line", data: src.dates.map((t: string) => [t, 30]), symbol: "none", lineStyle: { opacity: 0 }, stack: "zg", areaStyle: { color: cssVar("--zone-green") }, itemStyle: { color: cssVar("--zone-green") }, silent: true },
      { name: nm, type: "line", data: src.dates.map((t: string, i: number) => [t, src.rsi[i]]), showSymbol: which !== "d", symbol: "circle", symbolSize: 3,
        itemStyle: { color: c }, lineStyle: { color: c, width: 1.4 }, z: 6,
        markLine: { silent: true, symbol: "none", label: { color: cssVar("--ink2"), fontSize: 10, formatter: "{b}" }, data: [
          { yAxis: 70, name: "70 牛市", lineStyle: { color: cssVar("--accent"), type: "dashed", width: 1.2 } },
          { yAxis: 60, name: "60", lineStyle: { color: cssVar("--warn"), type: "dotted", width: 1 } },
          { yAxis: 40, name: "40", lineStyle: { color: cssVar("--good"), type: "dotted", width: 1 } },
          { yAxis: 30, name: "30 熊市", lineStyle: { color: cssVar("--good"), type: "dashed", width: 1.2 } }] } },
    ],
  }, src.dates, st.start);
}

function optM4(d: Legacy, st: PanelState): any {
  const f = d.fund;
  const mode = st.ymode || "price";
  const rollOnly = mode === "rollonly";
  const runs = areaRuns(f.dates, f.rolling3y, (v) => v > 30);
  const ri = rollOnly ? 0 : 1;
  const rollSeries: any = {
    name: "三年滚动年化 %", type: "line", xAxisIndex: ri, yAxisIndex: ri,
    data: f.dates.map((t: string, i: number) => [t, f.rolling3y[i]]), symbol: "none",
    itemStyle: { color: cssVar("--s-roll") }, lineStyle: { color: cssVar("--s-roll"), width: 1.4 }, z: 6,
    areaStyle: { color: "rgba(192,57,43,0.06)" },
    markLine: { silent: true, symbol: "none", label: { color: cssVar("--ink2"), fontSize: 10, formatter: "{b}", position: "insideStartTop" }, data: [
      { yAxis: 30, name: "泡沫 30", lineStyle: { color: cssVar("--accent"), type: "dashed", width: 1.3 } },
      { yAxis: 0, name: "0", lineStyle: { color: cssVar("--ink2"), type: "dotted", width: 1 } },
      { yAxis: -10, name: "抄底 −10", lineStyle: { color: cssVar("--good"), type: "dashed", width: 1.3 } }] },
    markArea: runs.length ? { silent: true, itemStyle: { color: cssVar("--zone-red") }, data: runs.map((r) => [{ xAxis: r[0].xAxis, yAxis: 30 }, { xAxis: r[1].xAxis }]) } : undefined,
  };
  const fundSeries = {
    name: "偏股型基金指数", type: "line", xAxisIndex: 0, yAxisIndex: 0,
    data: f.dates.map((t: string, i: number) => [t, f.close[i]]), symbol: "none",
    itemStyle: { color: cssVar("--s-fund") }, lineStyle: { color: cssVar("--s-fund"), width: 1.6 }, z: 5,
  };
  const fundAxis = valAxis("基金指数", mode === "log" ? { type: "log", logBase: 10 } : {});
  const rollAxis = valAxis("三年滚动年化 %");
  let opt: any;
  if (rollOnly) {
    opt = { grid: { left: 58, right: 56, top: 34, bottom: 52 }, xAxis: [timeAxis()], yAxis: [rollAxis], series: [rollSeries], dataZoom: zoomCfg(0),
      legend: { top: 2, right: 4, textStyle: legendText(), data: ["三年滚动年化 %"] } };
  } else {
    rollAxis.gridIndex = 1;
    fundAxis.gridIndex = 0;
    opt = {
      grid: [{ left: 58, right: 56, top: 36, height: "46%" }, { left: 58, right: 56, top: "58%", height: "26%" }],
      xAxis: [Object.assign(timeAxis(), { gridIndex: 0, axisLabel: { show: false } }), Object.assign(timeAxis(), { gridIndex: 1 })],
      yAxis: [fundAxis, rollAxis], series: [fundSeries, rollSeries], dataZoom: zoomCfg([0, 1]),
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      legend: { top: 2, right: 4, textStyle: legendText(), data: ["偏股型基金指数", "三年滚动年化 %"] },
    };
  }
  opt.animation = false;
  opt.tooltip = baseTooltip((p) => dateFmtUnits(p, { "偏股型基金指数": "", "三年滚动年化 %": "%" }));
  return applyZoomStart(opt, f.dates, st.start);
}

// ---------------------------------------------------------------- 板块均线偏离度
function sectorOpt(d: Legacy, i: number, st: PanelState): any {
  const s = d.sectors?.[i];
  if (!s) return null;
  const HOT = 15;
  const rgb = cssVar("--devbar-rgb");
  const cHot = cssVar("--accent"), cCool = cssVar("--good"), cLnp = cssVar("--s-lnp"), cLne = cssVar("--s-lnema");
  const devPct = s.dev.map((v: any) => (v == null ? null : +(v * 100).toFixed(2)));
  const sv = startValueOf(s.dates, st.start);
  const span = sv ? (new Date(s.dates[s.dates.length - 1]).getTime() - new Date(sv).getTime()) / 864e5 : 99999;
  const secX = Object.assign(timeAxis(), { axisLabel: { color: cssVar("--ink2"), fontSize: 11, hideOverlap: true, formatter: (v: any) => (span < 75 ? fmtYYMMDD(v) : fmtYYMM(v)) } });
  const barData = s.dates.map((t: string, k: number) => {
    const v = devPct[k];
    if (v == null) return [t, null];
    const col = v >= HOT ? cHot : v <= -HOT ? cCool : `rgba(${rgb},${Math.abs(v) < 5 ? 0.3 : 0.55})`;
    return { value: [t, v], itemStyle: { color: col } };
  });
  const dz = zoomCfg(0);
  dz[0].filterMode = "filter";
  Object.assign(dz[1], { filterMode: "filter", bottom: 26, height: 14 });
  const tip = (params: any[]) => {
    let html = "<b>" + esc(params.length ? tipDate(params[0]) : "") + "</b>";
    ["均线偏离度", "收盘价对数价格", "ln(ema20)"].forEach((nm) => {
      for (const p of params) {
        if (p.seriesName !== nm) continue;
        const v = p.value && p.value.length ? p.value[1] : p.value;
        if (v == null || isNaN(v)) continue;
        html += "<br/>" + p.marker + " " + nm + "：<b>" + (nm === "均线偏离度" ? (+v).toFixed(2) + "%" : (+v).toFixed(4)) + "</b>";
      }
    });
    return html;
  };
  return applyZoomStart({
    animation: false, grid: { left: 58, right: 64, top: 44, bottom: 76 },
    legend: { top: 2, left: "center", itemWidth: 14, itemGap: 16, textStyle: legendText(), data: ["均线偏离度", "收盘价对数价格", "ln(ema20)"] },
    tooltip: baseTooltip(tip), xAxis: secX,
    yAxis: [valAxis("对数价格", { scale: true }),
      Object.assign(valAxis("偏离度 %", { scale: true }), { position: "right", splitLine: { show: false }, axisLabel: { color: cssVar("--ink2"), fontSize: 11, formatter: "{value}%" } })],
    dataZoom: dz,
    series: [
      { name: "均线偏离度", type: "bar", xAxisIndex: 0, yAxisIndex: 1, barWidth: 1, data: barData, itemStyle: { color: `rgba(${rgb},0.55)` }, z: 3,
        markLine: { silent: true, symbol: "none", label: { show: false }, data: [{ yAxis: 0 }], lineStyle: { color: cssVar("--line2"), type: "dotted", width: 1 } },
        markArea: { silent: true, data: [
          [{ yAxis: HOT, itemStyle: { color: cssVar("--zone-red") } }, { yAxis: "max" }],
          [{ yAxis: "min", itemStyle: { color: cssVar("--zone-green") } }, { yAxis: -HOT }]] } },
      { name: "收盘价对数价格", type: "line", xAxisIndex: 0, yAxisIndex: 0, symbol: "none", data: s.dates.map((t: string, k: number) => [t, s.lnP[k]]),
        itemStyle: { color: cLnp }, lineStyle: { color: cLnp, width: 1.5 }, z: 5,
        areaStyle: { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: hexA(cLnp, 0.1) }, { offset: 1, color: hexA(cLnp, 0) }] } } },
      { name: "ln(ema20)", type: "line", xAxisIndex: 0, yAxisIndex: 0, symbol: "none", data: s.dates.map((t: string, k: number) => [t, s.lnE[k]]),
        itemStyle: { color: cLne }, lineStyle: { color: cLne, width: 1.8 }, z: 6 },
    ],
  }, s.dates, st.start);
}

// ---------------------------------------------------------------- 宏观 EDB（n0-n4）
function bounds8F() {
  function b8(min: number, max: number) {
    if (!isFinite(min) || !isFinite(max) || max - min < 1e-9) return { lo: 0, hi: 1 };
    const raw = (max - min) / 8;
    const mag = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10));
    const step = Math.ceil(raw / mag - 1e-9) * mag;
    let lo = Math.floor(min / step + 1e-9) * step;
    let hi = lo + step * 8;
    while (hi < max - 1e-9) { lo += step; hi += step; }
    return { lo, hi };
  }
  return { min: (v: any) => b8(v.min, v.max).lo, max: (v: any) => b8(v.min, v.max).hi };
}
function macroLegend(): any {
  return { top: 2, left: "center", itemWidth: 14, itemGap: 14, textStyle: legendText() };
}
function macroDZ(): any[] {
  const dz = zoomCfg(0);
  dz[0].filterMode = "filter";
  Object.assign(dz[1], { filterMode: "filter", bottom: 26, height: 14 });
  return dz;
}
function macroGrid(right?: number): any {
  return { left: 58, right: right || 64, top: 44, bottom: 76 };
}

/** n1 归一化的基准日：显式设过就用它，否则取起点按钮对应的日期。 */
export function n1BaseDate(d: Legacy, st: PanelState): string | null {
  const span = d.macro?.[1]?.dates ?? [];
  return st.normBase || startValueOf(span, st.start);
}

function erpRollSeries(E: any): any[] {
  return ([["均值", "mean", "--neutral", 1.3], ["+1σ", "u1", "--good", 1], ["−1σ", "d1", "--accent", 1], ["+2σ", "u2", "--good", 1], ["−2σ", "d2", "--accent", 1]] as const)
    .map(([label, key, color, width]) => ({
      name: "3年" + label, type: "line", xAxisIndex: 0, yAxisIndex: 1, symbol: "none", silent: true, z: 3,
      data: E.dates.map((t: string, i: number) => [t, E[key][i]]).filter((p: any[]) => p[1] != null),
      itemStyle: { color: cssVar(color) }, lineStyle: { color: cssVar(color), width, type: "dotted" },
    }));
}

function macroOpt(d: Legacy, i: number, st: PanelState): any {
  const m = d.macro?.[i];
  if (!m) return null;
  const by: Record<string, any> = {};
  m.series.forEach((s: any) => { by[s.label] = s; });
  const span: string[] = m.dates;
  const sv = startValueOf(span, st.start);
  const spanDays = sv ? (new Date(span[span.length - 1]).getTime() - new Date(sv).getTime()) / 864e5 : 99999;
  const ln = (lbl: string, y: number, color: string, w: number, extra?: any) => {
    const data = seriesPoints(by[lbl], span);
    if (!data) return null;
    const o: any = { name: lbl, type: "line", xAxisIndex: 0, yAxisIndex: y, symbol: "none", z: 5, connectNulls: true, data, itemStyle: { color }, lineStyle: { color, width: w } };
    if (extra) Object.assign(o, extra);
    return o;
  };
  const names = m.series.map((s: any) => s.label);
  const cA = cssVar("--s-close"), cE = cssVar("--accent");
  let opt: any;
  if (i === 0) {
    // A股风险溢价：全A（左）+ ERP（右，逆向刻度：便宜在底、贵在顶）
    const erp = by["A股ERP"];
    let erpSeries: any = null;
    if (erp) {
      const pts = seriesPoints(erp, span) || [];
      const data = pts.map((p: any) => [p[0], p[1] == null ? null : +(+p[1]).toFixed(3)]);
      const evs: number[] = [];
      pts.forEach((p: any) => { if (p[1] != null) evs.push(+p[1]); });
      const ml: any = { silent: true, symbol: "none", label: { color: cssVar("--ink2"), fontSize: 10, formatter: "{b}", position: "insideEndTop" }, data: [] };
      if (evs.length > 2) {
        const mean = evs.reduce((s, x) => s + x, 0) / evs.length;
        const sd = Math.sqrt(evs.reduce((s, x) => s + (x - mean) * (x - mean), 0) / evs.length);
        ml.data.push({ yAxis: +mean.toFixed(2), name: "均值 " + f2(mean), lineStyle: { color: cssVar("--neutral"), type: "dashed", width: 1.2 } });
        ml.data.push({ yAxis: +(mean + sd).toFixed(2), name: "+1σ", lineStyle: { color: cssVar("--good"), type: "dotted", width: 1 } });
        ml.data.push({ yAxis: +(mean - sd).toFixed(2), name: "−1σ", lineStyle: { color: cssVar("--accent"), type: "dotted", width: 1 } });
        ml.data.push({ yAxis: +(mean + 2 * sd).toFixed(2), name: "+2σ", lineStyle: { color: cssVar("--good"), type: "dotted", width: 1, opacity: 0.65 } });
        ml.data.push({ yAxis: +(mean - 2 * sd).toFixed(2), name: "−2σ", lineStyle: { color: cssVar("--accent"), type: "dotted", width: 1, opacity: 0.65 } });
      }
      erpSeries = { name: "A股ERP", type: "line", xAxisIndex: 0, yAxisIndex: 1, symbol: "none", z: 5, connectNulls: true, data, itemStyle: { color: cE }, lineStyle: { color: cE, width: 1.6 }, markLine: ml };
    }
    const roll = st.ymode === "roll" && d.chips?.erp ? erpRollSeries(d.chips.erp) : null;
    if (roll && erpSeries) delete erpSeries.markLine;
    opt = {
      yAxis: [valAxis("点", { scale: true }), Object.assign(valAxis("ERP", { scale: true, inverse: true }), { position: "right", splitLine: { show: false } })],
      series: [erpSeries, ln("万得全A", 0, cA, 1.6), ...(roll ?? [])], legend: Object.assign(macroLegend(), { data: names }),
    };
  } else if (i === 1) {
    // 风格比价：默认归一化 Base=100（视窗起点重定基）；可切原始比值双轴
    if (st.ymode !== "raw") {
      const base = n1BaseDate(d, st);
      const mk = (lbl: string, color: string, w: number) => {
        const pts = normSeries(by[lbl], span, base);
        if (!pts) return null;
        return { name: lbl, type: "line", xAxisIndex: 0, yAxisIndex: 0, symbol: "none", z: 5, connectNulls: true, data: pts, itemStyle: { color }, lineStyle: { color, width: w } } as any;
      };
      const vs = mk("沪深300/全A（价值）", cssVar("--v-value"), 1.5);
      if (vs) vs.markLine = { silent: true, symbol: "none", label: { color: cssVar("--ink2"), fontSize: 10, formatter: "{b}" },
        data: [{ yAxis: 100, name: "基准 100", lineStyle: { color: cssVar("--line2"), type: "dashed", width: 1 } }] };
      opt = {
        grid: { left: 58, right: 24, top: 44, bottom: 52 },
        yAxis: [valAxis("相对强弱（Base=100）", { scale: true })],
        series: [vs, mk("创业板指/全A（成长）", cssVar("--v-growth"), 1.4), mk("中证2000/全A（微盘）", cssVar("--v-micro"), 1.4)],
        legend: { top: 2, left: "center", itemWidth: 14, itemGap: 12, textStyle: legendText() },
      };
    } else {
      opt = {
        grid: { left: 58, right: 64, top: 44, bottom: 52 },
        yAxis: [valAxis("比值", { scale: true }), Object.assign(valAxis("比值", { scale: true }), { position: "right", splitLine: { show: false } })],
        series: [ln("沪深300/全A（价值）", 1, cssVar("--v-value"), 1.5), ln("创业板指/全A（成长）", 0, cssVar("--v-growth"), 1.4), ln("中证2000/全A（微盘）", 0, cssVar("--v-micro"), 1.4)],
        legend: { top: 2, left: "center", itemWidth: 14, itemGap: 12, textStyle: legendText() },
      };
    }
  } else if (i === 2) {
    // 大类资产：点（全A，左）+ %（房价同比，右）+ 元（30Y，右外挂），三轴 8 等分对齐
    const b8 = bounds8F();
    const y30 = Object.assign(valAxis("元（30Y）", { min: b8.min, max: b8.max, splitNumber: 8 }), { position: "right", offset: 48, splitLine: { show: false }, axisLabel: { color: cssVar("--ink2"), fontSize: 11 } });
    opt = {
      grid: macroGrid(110),
      yAxis: [valAxis("点", { min: b8.min, max: b8.max, splitNumber: 8 }),
        Object.assign(valAxis("%", { min: b8.min, max: b8.max, splitNumber: 8 }), { position: "right", splitLine: { show: false }, axisLabel: { color: cssVar("--ink2"), fontSize: 11, formatter: "{value}%" } }), y30],
      series: [ln("万得全A", 0, cA, 1.6),
        ln("二手房价格同比", 1, cssVar("--third"), 1.4, { lineStyle: { color: cssVar("--third"), width: 1.4, type: "dashed" } }),
        ln("新房价格同比", 1, cssVar("--contrast"), 1.6),
        ln("30年国债期货", 2, cssVar("--neutral"), 1.4, { lineStyle: { color: cssVar("--neutral"), width: 1.4, type: "dotted" } })],
      legend: macroLegend(),
    };
  } else if (i === 3) {
    // 剩余流动性：%（M2−GDP，左）+ 点（全A，左外挂）+ %（商品房，右）
    const b8 = bounds8F();
    const yA = Object.assign(valAxis("点（全A）", { min: b8.min, max: b8.max, splitNumber: 8 }), { position: "left", offset: 48, splitLine: { show: false }, axisLabel: { color: cssVar("--ink2"), fontSize: 11 } });
    opt = {
      grid: { left: 110, right: 64, top: 44, bottom: 76 },
      yAxis: [valAxis("%", { min: b8.min, max: b8.max, splitNumber: 8 }), yA,
        Object.assign(valAxis("%", { min: b8.min, max: b8.max, splitNumber: 8 }), { position: "right", splitLine: { show: false }, axisLabel: { color: cssVar("--ink2"), fontSize: 11, formatter: "{value}%" } })],
      series: [ln("万得全A", 1, cA, 1.6), ln("M2同比−GDP同比", 0, cE, 1.6),
        ln("商品房销售额累计同比", 2, cssVar("--contrast"), 1.4, { lineStyle: { color: cssVar("--contrast"), width: 1.4, type: "dashed" } })],
      legend: macroLegend(),
    };
  } else {
    // 黄金与美债实际利率：右轴默认倒置
    const inv = st.ymode !== "raw";
    opt = {
      yAxis: [valAxis("美元/盎司", { scale: true }),
        Object.assign(valAxis("%" + (inv ? "（倒置）" : ""), { scale: true, inverse: inv }), { position: "right", splitLine: { show: false }, axisLabel: { color: cssVar("--ink2"), fontSize: 11, formatter: "{value}%" } })],
      series: [ln("COMEX黄金", 0, cE, 1.6), ln("美债10Y实际收益率", 1, cssVar("--contrast"), 1.6)],
      legend: Object.assign(macroLegend(), { data: names }),
    };
  }
  opt.animation = false;
  if (!opt.grid) opt.grid = macroGrid();
  opt.series = opt.series.filter(Boolean);
  opt.tooltip = baseTooltip((p) => dateFmt(p, names));
  opt.xAxis = Object.assign(timeAxis(), { axisLabel: { color: cssVar("--ink2"), fontSize: 11, hideOverlap: true, formatter: (v: any) => (spanDays < 75 ? fmtYYMMDD(v) : fmtYYMM(v)) } });
  opt.dataZoom = macroDZ();
  if (i === 1) Object.assign(opt.dataZoom[1], { bottom: 6, height: 18 });
  return applyZoomStart(opt, span, st.start);
}

// ---------------------------------------------------------------- 红利资产择时
function dividendOpt(d: Legacy, st: PanelState): any {
  const m = d.dividend;
  if (!m) return null;
  const span: string[] = m.dates;
  const names = ["中证红利全收益（右轴）", "股债收益差", "均值"];
  const ln = (lbl: string, y: number, color: string, w: number, arr: any[]) => ({
    name: lbl, type: "line", xAxisIndex: 0, yAxisIndex: y, symbol: "none", connectNulls: true, z: 6,
    data: span.map((t, k) => [t, arr[k]]), itemStyle: { color }, lineStyle: { color, width: w },
  });
  const bandPair = (name: string, lo: any[], hi: any[], fill: string) => [
    { name: name + "底", type: "line", xAxisIndex: 0, yAxisIndex: 0, symbol: "none", stack: name, stackStrategy: "all", z: 1, silent: true,
      lineStyle: { opacity: 0 }, areaStyle: { color: "transparent" }, data: span.map((t, k) => [t, lo[k]]) },
    { name: name + "宽", type: "line", xAxisIndex: 0, yAxisIndex: 0, symbol: "none", stack: name, stackStrategy: "all", z: 1, silent: true,
      lineStyle: { opacity: 0 }, areaStyle: { color: fill }, data: span.map((t, k) => [t, lo[k] == null || hi[k] == null ? null : +(hi[k] - lo[k]).toFixed(2)]) },
  ];
  const bandC = cssVar("--third");
  return applyZoomStart({
    animation: false, grid: macroGrid(), legend: Object.assign(macroLegend(), { data: names }),
    tooltip: baseTooltip((p) => dateFmt(p, names)),
    xAxis: Object.assign(timeAxis(), { axisLabel: { color: cssVar("--ink2"), fontSize: 11, hideOverlap: true, formatter: (v: any) => fmtYYMM(v) } }),
    yAxis: [Object.assign(valAxis("%", { scale: true }), { axisLabel: { color: cssVar("--ink2"), fontSize: 11, formatter: "{value}%" } }),
      Object.assign(valAxis("点", { scale: true }), { position: "right", splitLine: { show: false } })],
    dataZoom: macroDZ(),
    series: [
      { name: names[0], type: "line", xAxisIndex: 0, yAxisIndex: 1, symbol: "none", connectNulls: true, z: 2, data: span.map((t, k) => [t, m.index[k]]),
        itemStyle: { color: "rgba(130,130,124,.55)" }, lineStyle: { color: "rgba(130,130,124,.4)", width: 1 }, areaStyle: { color: "rgba(140,140,135,.30)" } },
      Object.assign(ln("股债收益差", 0, cssVar("--s-close"), 2, m.spread), d.regime ? { markLine: {
        silent: true, symbol: "none", label: { color: cssVar("--ink2"), fontSize: 10, formatter: "{b}", position: "insideEndTop" },
        data: [{ yAxis: 3.0, name: "3.0% 参考下沿" }, { yAxis: 3.8, name: "3.8% 参考上沿" }].map((x) => ({ ...x, lineStyle: { color: cssVar("--ink2"), type: "dashed", width: 1 } })),
      } } : {}),
      ln("均值", 0, cssVar("--ch-mean"), 1.7, m.mean),
      ...bandPair("b2", m.band2d, m.band2u, hexA(bandC, 0.1)),
      ...bandPair("b1", m.band1d, m.band1u, hexA(bandC, 0.18)),
    ],
  }, span, st.start);
}

// ---------------------------------------------------------------- 风格赔率（so1 / so2）
function styleOddsOpt(d: Legacy, gi: number, st: PanelState): any {
  const G = d.style_odds?.[gi === 0 ? "g1" : "g2"];
  if (!G || !G.dates?.length) return null;
  const span: string[] = G.dates;
  const cSpread = cssVar("--s-close"), cMa = cssVar("--s-ma"), cRsi = cssVar("--hog-cpi");
  const names = ["40日收益差", "MA242", "RSI14", "RSI MA242"];
  const ln = (y: number, arr: any[], name: string, color: string, w: number, dash: string | null, z: number) => ({
    name, type: "line", xAxisIndex: y, yAxisIndex: y, symbol: "none", connectNulls: true, z,
    data: span.map((t, k) => [t, arr[k]]), itemStyle: { color }, lineStyle: { color, width: w, type: dash || "solid" },
  }) as any;
  const spreadAxis = Object.assign(valAxis("收益差 %", gi === 1 ? { scale: true, min: -40 } : { scale: true }), { axisLabel: { color: cssVar("--ink2"), fontSize: 11, formatter: "{value}%" }, gridIndex: 0 });
  const rsiAxis = Object.assign(valAxis("RSI14", { min: 0, max: 100 }), { gridIndex: 1 });
  const series = [ln(0, G.spread, "40日收益差", cSpread, 1.5, null, 6), ln(0, G.ma, "MA242", cMa, 1.4, "dashed", 5), ln(1, G.rsi, "RSI14", cRsi, 1.4, null, 6), ln(1, G.rsi_ma, "RSI MA242", cMa, 1.3, "dashed", 5)];
  series[0].markLine = { silent: true, symbol: "none", label: { color: cssVar("--ink2"), fontSize: 10, formatter: "{b}", position: "insideEndTop" }, data: [
    { yAxis: G.p90, name: "P90 " + f2(G.p90) + "%", lineStyle: { color: cssVar("--accent"), type: "dotted", width: 1.2 } },
    { yAxis: G.p10, name: "P10 " + f2(G.p10) + "%", lineStyle: { color: cssVar("--good"), type: "dotted", width: 1.2 } },
    { yAxis: 0, name: "0%", lineStyle: { color: cssVar("--line2"), type: "solid", width: 1 } }] };
  series[2].markLine = { silent: true, symbol: "none", label: { color: cssVar("--ink2"), fontSize: 10, formatter: "{b}", position: "insideEndTop" }, data: [
    { yAxis: 70, name: "超买 70", lineStyle: { color: cssVar("--accent"), type: "dotted", width: 1.2 } },
    { yAxis: 30, name: "超卖 30", lineStyle: { color: cssVar("--good"), type: "dotted", width: 1.2 } }] };
  series[2].markArea = { silent: true, data: [
    [{ yAxis: 70, itemStyle: { color: cssVar("--zone-red") } }, { yAxis: "max" }],
    [{ yAxis: "min", itemStyle: { color: cssVar("--zone-green") } }, { yAxis: 30 }]] };
  return applyZoomStart({
    animation: false,
    grid: [{ left: 58, right: 30, top: 40, height: "40%" }, { left: 58, right: 30, top: "60%", height: "23%" }],
    xAxis: [Object.assign(timeAxis(), { gridIndex: 0, axisLabel: { show: false } }), Object.assign(timeAxis(), { gridIndex: 1 })],
    yAxis: [spreadAxis, rsiAxis], dataZoom: zoomCfg([0, 1]), axisPointer: { link: [{ xAxisIndex: "all" }] },
    legend: { top: 2, right: 4, itemWidth: 14, itemGap: 12, textStyle: legendText(), data: names },
    tooltip: baseTooltip((p) => {
      let html = "<b>" + esc(p.length ? tipDate(p[0]) : "") + "</b>";
      p.forEach((q: any) => {
        if (names.indexOf(q.seriesName) < 0) return;
        const v = q.value && q.value.length ? q.value[1] : q.value;
        if (v == null || isNaN(v)) return;
        const isRsi = q.seriesName === "RSI14" || q.seriesName === "RSI MA242";
        html += "<br/>" + q.marker + " " + esc(q.seriesName) + "：<b>" + f2(v) + "</b>" + (isRsi ? "" : "%");
      });
      return html;
    }),
    series,
  }, span, st.start);
}

// ---------------------------------------------------------------- 白酒（lq1-lq3）与猪周期
function liquorPeOpt(d: Legacy): any {
  const L = d.liquor;
  if (!L) return null;
  const pe = L.pe;
  const years: Record<string, Record<string, number>> = {};
  const mmddSet: Record<string, 1> = {};
  for (let k = 0; k < pe.dates.length; k++) {
    const v = pe.pe[k];
    if (v == null) continue;
    const y = pe.dates[k].slice(0, 4), md = pe.dates[k].slice(5);
    (years[y] = years[y] || {})[md] = v;
    mmddSet[md] = 1;
  }
  const ys = Object.keys(years).sort();
  if (!ys.length) return null;
  const mmdd = Object.keys(mmddSet).sort();
  const palette = [cssVar("--ch-s1"), cssVar("--s-close"), cssVar("--accent"), cssVar("--warn"), cssVar("--v-micro")];
  const series = ys.map((y, i) => {
    const last = i === ys.length - 1;
    const col = last ? cssVar("--accent") : palette[Math.min(i, palette.length - 1)];
    const o: any = { name: y, type: "line", symbol: "circle", symbolSize: 2.5, showSymbol: false, connectNulls: true,
      data: mmdd.map((m) => (m in years[y] ? years[y][m] : null)), itemStyle: { color: col }, lineStyle: { color: col, width: last ? 2 : 1.3 }, z: last ? 6 : 4 };
    if (i === 0) {
      o.markLine = { silent: true, symbol: "none", label: { color: cssVar("--ink2"), fontSize: 10, formatter: "{b}" }, data: [
        { yAxis: 18, name: "18x 底部阈值", lineStyle: { color: cssVar("--good"), type: "dashed", width: 1.2 } },
        { yAxis: 25, name: "25x 高估阈值", lineStyle: { color: cssVar("--accent"), type: "dashed", width: 1.2 } }] };
      o.markArea = { silent: true, data: [
        [{ yAxis: 25, itemStyle: { color: cssVar("--zone-red") } }, { yAxis: "max" }],
        [{ yAxis: "min", itemStyle: { color: cssVar("--zone-green") } }, { yAxis: 18 }]] };
    }
    return o;
  });
  return {
    animation: false, grid: { left: 52, right: 20, top: 30, bottom: 52 },
    legend: { top: 2, right: 4, textStyle: legendText(), data: ys },
    tooltip: baseTooltip((p) => {
      let html = "<b>" + esc(p.length ? p[0].axisValue : "") + "</b>";
      p.forEach((q: any) => {
        const v = q.value && q.value.length ? q.value[1] : q.value;
        if (v == null) return;
        html += "<br/>" + q.marker + " " + esc(q.seriesName) + " 年：<b>" + f2(v) + "x</b>";
      });
      return html;
    }),
    xAxis: { type: "category", data: mmdd, boundaryGap: false, axisLine: { lineStyle: { color: cssVar("--line2") } }, axisLabel: { color: cssVar("--ink2"), fontSize: 10.5, interval: 30 } },
    yAxis: valAxis("PE(TTM)"), dataZoom: zoomCfg(), series,
  };
}

function liquorMaotaiOpt(d: Legacy): any {
  const m = d.liquor?.maotai;
  if (!m) return null;
  const c1 = cssVar("--accent"), c2 = cssVar("--s-close");
  const names = ["批价/出厂价（左轴）", "茅台PE/沪深300（右轴）"];
  return {
    animation: false, grid: { left: 52, right: 56, top: 30, bottom: 52 },
    legend: { top: 2, left: "center", textStyle: legendText(), data: names },
    tooltip: baseTooltip((p) => dateFmt(p, names)), xAxis: timeAxis(),
    yAxis: [valAxis("批价/出厂价", { scale: true }), Object.assign(valAxis("相对PE", { scale: true }), { position: "right", splitLine: { show: false } })],
    dataZoom: zoomCfg(),
    series: [
      { name: names[0], type: "line", xAxisIndex: 0, yAxisIndex: 0, symbol: "none", connectNulls: true, z: 5, data: m.dates.map((t: string, k: number) => [t, m.ratio[k]]), itemStyle: { color: c1 }, lineStyle: { color: c1, width: 1.5 } },
      { name: names[1], type: "line", xAxisIndex: 0, yAxisIndex: 1, symbol: "none", connectNulls: true, z: 5, data: m.dates.map((t: string, k: number) => [t, m.relpe[k]]), itemStyle: { color: c2 }, lineStyle: { color: c2, width: 1.4, type: "dashed" } },
    ],
  };
}

function liquorBoatOpt(d: Legacy): any {
  const b = d.liquor?.boat;
  if (!b) return null;
  const n = b.left_dates.length;
  const rv: any[] = [];
  for (let k = 0; k < n; k++) rv.push(k < b.right_vals.length ? b.right_vals[k] : null);
  const names = ["白酒-2012~2016（左轴）", "白酒-2024~今（右轴）"];
  const cOld = cssVar("--s-close"), cNew = cssVar("--accent");
  return {
    animation: false, grid: { left: 62, right: 64, top: 30, bottom: 52 },
    legend: { top: 2, left: "center", textStyle: legendText(), data: names },
    tooltip: baseTooltip((p) => {
      const i = p.length ? p[0].dataIndex : -1;
      let html = "<b>" + esc(b.left_dates[i] || "") + "</b>";
      if (b.right_dates && b.right_dates[i]) html += " ↔ <b>" + esc(b.right_dates[i]) + "</b>";
      p.forEach((q: any) => {
        const v = q.value && q.value.length ? q.value[1] : q.value;
        if (v == null) return;
        html += "<br/>" + q.marker + " " + esc(q.seriesName) + "：<b>" + f2(v) + "</b>";
      });
      return html;
    }),
    xAxis: { type: "category", data: b.left_dates, boundaryGap: false, axisLine: { lineStyle: { color: cssVar("--line2") } },
      axisLabel: { color: cssVar("--ink2"), fontSize: 10.5, hideOverlap: true, formatter: (v: any) => fmtYYMM(v) } },
    yAxis: [valAxis("白酒指数 (2012~2016)", { scale: true }), Object.assign(valAxis("白酒指数 (2024~今)", { scale: true }), { position: "right", splitLine: { show: false } })],
    dataZoom: zoomCfg(),
    series: [
      { name: names[0], type: "line", xAxisIndex: 0, yAxisIndex: 0, symbol: "none", connectNulls: true, z: 5, data: b.left_vals, itemStyle: { color: cOld }, lineStyle: { color: cOld, width: 1.6 },
        markLine: { silent: true, symbol: "none", label: { color: cssVar("--ink2"), fontSize: 10, formatter: "{b}", position: "insideEndTop" },
          data: [{ xAxis: b.left_dates[0], name: "对标起点", lineStyle: { color: cssVar("--warn"), type: "dashed", width: 1.2 } }] } },
      { name: names[1], type: "line", xAxisIndex: 0, yAxisIndex: 1, symbol: "none", connectNulls: true, z: 6, data: rv, itemStyle: { color: cNew }, lineStyle: { color: cNew, width: 1.6 } },
    ],
  };
}

export function monthAdd(t: string, n: number): string {
  let y = +t.slice(0, 4);
  let m = +t.slice(5, 7) - 1 + n;
  y += Math.floor(m / 12);
  m = ((m % 12) + 12) % 12;
  return y + "-" + (m + 1 < 10 ? "0" : "") + (m + 1);
}

export function hogLead(d: Legacy, st: PanelState): number {
  return st.lead != null ? st.lead : d.hog?.lead_months == null ? 6 : d.hog.lead_months;
}

function hogOpt(d: Legacy, st: PanelState): any {
  const H = d.hog;
  if (!H || !H.dates?.length) return null;
  const lead = hogLead(d, st);
  const all: Record<string, 1> = {}, cpiMap: Record<string, number> = {}, sowMap: Record<string, number> = {};
  for (let k = 0; k < H.dates.length; k++) {
    const t = H.dates[k];
    all[t] = 1;
    if (H.cpi[k] != null) cpiMap[t] = H.cpi[k];
    if (H.sow[k] != null) { const s2 = monthAdd(t, lead); sowMap[s2] = H.sow[k]; all[s2] = 1; }
  }
  const cats = Object.keys(all).sort();
  const cpi = cats.map((t) => (t in cpiMap ? cpiMap[t] : null));
  const sow = cats.map((t) => (t in sowMap ? sowMap[t] : null));
  const cC = cssVar("--hog-cpi"), cS = cssVar("--hog-sow");
  const nm = ["能繁母猪存栏同比（左轴·倒置·前移" + lead + "个月）", "CPI：猪肉 当月同比（右轴·现实值）"];
  const pctAxis = { axisLabel: { color: cssVar("--ink2"), fontSize: 11, formatter: (v: number) => v + "%" } };
  const gFrom = monthAdd(H.last_cpi || H.dates[H.dates.length - 1], 1);
  const gTo = monthAdd(H.last_sow || H.dates[H.dates.length - 1], lead);
  const symLo = (v: any) => -Math.ceil((Math.max(Math.abs(v.min), Math.abs(v.max)) || 1) / 5) * 5;
  const symHi = (v: any) => Math.ceil((Math.max(Math.abs(v.min), Math.abs(v.max)) || 1) / 5) * 5;
  const catAxis = (top: boolean) => ({
    type: "category", data: cats, boundaryGap: false, ...(top ? { position: "top", axisLine: { show: false }, axisTick: { show: false } } : { axisLine: { lineStyle: { color: cssVar("--line2") } } }),
    axisLabel: { color: cssVar("--ink2"), fontSize: 10.5, interval: 11, formatter: (v: any) => fmtYYMM(v) }, splitLine: { show: false },
  });
  return {
    animation: false, grid: { left: 58, right: 58, top: 52, bottom: 64 },
    legend: { top: 2, left: "center", itemWidth: 14, itemGap: 18, textStyle: legendText(), data: nm },
    tooltip: baseTooltip((p) => {
      const i = p.length ? p[0].dataIndex : -1;
      let html = "<b>" + esc(cats[i] || "") + "</b>";
      p.forEach((q: any) => {
        if (q.value == null) return;
        html += "<br/>" + q.marker + " " + esc(q.seriesName) + "：<b>" + f2(q.value) + "%</b>";
      });
      if (i >= 0 && cats[i] > (H.last_cpi || "")) html += "<br/><span style='color:" + cssVar("--ink2") + "'>（指引区间：存栏已前移 " + lead + " 个月，对应未来猪价）</span>";
      return html;
    }),
    xAxis: [catAxis(false), catAxis(true)],
    yAxis: [
      Object.assign(valAxis("能繁母猪存栏同比", { scale: true, inverse: true, min: symLo, max: symHi }), { position: "left", nameLocation: "middle", nameGap: 46, nameRotate: 90 }, pctAxis),
      Object.assign(valAxis("CPI 猪肉同比", { scale: true, min: symLo, max: symHi }), { position: "right", nameLocation: "middle", nameGap: 42, nameRotate: -90, splitLine: { show: false } }, pctAxis),
    ],
    dataZoom: zoomCfg(0),
    series: [
      { name: nm[0], type: "line", xAxisIndex: 0, yAxisIndex: 0, symbol: "none", connectNulls: true, z: 6, data: sow, itemStyle: { color: cS }, lineStyle: { color: cS, width: 1.7 },
        markArea: { silent: true, itemStyle: { color: "rgba(31,58,95,0.075)" }, data: [[{ xAxis: gFrom }, { xAxis: gTo }]] } },
      { name: nm[1], type: "line", xAxisIndex: 0, yAxisIndex: 1, symbol: "none", connectNulls: true, z: 5, data: cpi, itemStyle: { color: cC }, lineStyle: { color: cC, width: 1.7 },
        markLine: { silent: true, symbol: "none", label: { show: false }, data: [{ yAxis: 0, lineStyle: { color: cssVar("--line2"), width: 1 } }] } },
    ],
  };
}

/** 面板 ID → ECharts 配置（ID 与旧看板一致）。 */
export function buildOption(id: string, d: Legacy, st: PanelState): any {
  if (id === "m1") return d.anchor && optM1(d, st);
  if (id === "m2") return d.rsi_d && rsiOpt(d, "d", st);
  if (id === "m3") return d.rsi_w && rsiOpt(d, "w", st);
  if (id === "m4") return d.fund && optM4(d, st);
  if (id === "lq1") return liquorPeOpt(d);
  if (id === "lq2") return liquorMaotaiOpt(d);
  if (id === "lq3") return liquorBoatOpt(d);
  if (id === "hog") return hogOpt(d, st);
  if (id === "so1") return styleOddsOpt(d, 0, st);
  if (id === "so2") return styleOddsOpt(d, 1, st);
  if (id === "n5") return dividendOpt(d, st);
  if (/^s\d$/.test(id)) return sectorOpt(d, +id.slice(1), st);
  if (/^n\d$/.test(id)) return macroOpt(d, +id.slice(1), st);
  return null;
}
