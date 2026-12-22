/* eslint-disable @typescript-eslint/no-explicit-any */
// 财务筛选：低估、兑现型、叙事反算、季报跟踪、PB-ROE、筹码结构。数据是 wb 算好的结果表，工作台不重算；
// 名单范围和默认顺序与《工作台.xlsx》对应页签一致，阈值说明从 meta.json 读。
import { useMemo } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ApiError } from "../api/client";
import { rowsOf, useFinMeta, useFinView, type FinMeta, type FinView, type Row, type ViewPayload } from "../api/fin";
import { useSystemStatus, useTaskAction, useTasks } from "../api/hooks";
import { Chart } from "../board/Chart";
import { FinTable, type SortState } from "../components/FinTable";
import { PickBar, usePick } from "../components/Watch";
import { DegradeBanner } from "../components/Status";
import { useKbCoverage, type CoverageBrief } from "../api/kb";
import { applyFilter, beatTag, download, fmt, industries, sortRows, toCsv, type Col } from "../lib/fin";
import { dirClass, ratingClass } from "../lib/kb";
import { useListCtx } from "../store/listctx";

const TABS: { key: FinView; label: string }[] = [
  { key: "low", label: "低估" },
  { key: "real", label: "兑现型" },
  { key: "narrative", label: "叙事反算" },
  { key: "quarterly", label: "季报跟踪" },
  { key: "pbroe", label: "PB-ROE" },
  { key: "chip", label: "筹码结构" },
];
const NARR = ["衰退叙事", "下滑叙事", "平台叙事", "温和成长", "长坡厚雪", "极限叙事", "困境反转", "亏损/特殊"];
const CHIP_COLS: Col[] = [
  { key: "主导资金", label: "主导资金", fmt: "text", tip: "筹码主表：保险/公募/ETF/外资/南向中占总股本最高的一类" },
  { key: "边际资金", label: "边际资金", fmt: "text", tip: "筹码主表：最近一季占比变动最大的一类" },
  { key: "边际方向", label: "方向", fmt: "text" },
];

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
}

interface ViewState {
  q: string;
  ind: string;
  mcap: number;
  sort: SortState;
  chips: boolean;
  dom: string;
  extra: string; // 各子视图自己的条件：命中数、规则、叙事分档、报告期等
  extra2: string;
  cov?: string; // 覆盖：""（不限）/ yes 只看已覆盖 / no 只看未覆盖
}
const DEF: ViewState = { q: "", ind: "", mcap: 0, sort: { key: null, dir: 0 }, chips: false, dom: "", extra: "", extra2: "", cov: "" };
const COV_COL: Col = { key: "_cov", label: "覆盖/评级", fmt: "text", tip: "研究知识库里的覆盖档位和评级；悬停看目标价和最近一条边际变化" };

/** 把研究知识库的覆盖摘要并进名单行：_cov 用于排序和导出（如“L1 Buy”），_covInfo 用于显示。 */
function withCoverage(rows: Row[], cov: Record<string, CoverageBrief> | undefined): Row[] {
  if (!cov) return rows;
  return rows.map((r) => {
    const c = cov[String(r.code ?? "")] ?? (r.hk_code ? cov[String(r.hk_code)] : undefined);
    if (!c) return { ...r, _cov: null };
    return { ...r, _cov: `${c.coverage_level || "L1"} ${c.rating || c.rating_raw || "未评级"}`.trim() };
  });
}

function CovCell({ r, cov }: { r: Row; cov?: Record<string, CoverageBrief> }) {
  const c = cov?.[String(r.code ?? "")] ?? (r.hk_code ? cov?.[String(r.hk_code)] : undefined);
  if (!c) return <span className="muted">-</span>;
  const tip = [c.target_raw ? `目标价 ${c.target_raw} ${c.currency}` : "", c.rating_date ? `评级 ${c.rating_date}` : "",
    c.latest_change_date ? `最近边际变化 ${c.latest_change_date} ${c.latest_change_direction || ""} ${c.latest_change_title || ""}` : "", c.vault].filter(Boolean).join("\n");
  return (
    <span title={tip}>
      <span className={`pill ${ratingClass(c.rating)}`}>{c.rating || c.rating_raw || "未评级"}</span>
      {c.latest_change_direction && <span className={`pill ${dirClass(c.latest_change_direction)}`} style={{ marginLeft: 4 }}>{c.latest_change_direction}</span>}
      <small>{c.coverage_level}</small>
    </span>
  );
}

function useViewState(key: string): [ViewState, (p: Partial<ViewState>) => void] {
  const saved = useListCtx((s) => s.views[key]) as ViewState | undefined;
  const save = useListCtx((s) => s.saveView);
  const st = saved ?? DEF;
  return [st, (p) => save(key, { ...st, ...p })];
}

// ---------------------------------------------------------------- 读取按钮与状态
function ImportButton() {
  const { data: tasks } = useTasks();
  const action = useTaskAction();
  const t = tasks?.types.find((x) => x.type === "fin.import");
  const run = t?.active_run ? tasks?.runs.find((r) => r.id === t.active_run) : undefined;
  const busy = !!run && (run.status === "queued" || run.status === "running");
  const reason = t?.disabled_reason ?? (run ? "上一次读取还没结束" : null);
  return (
    <span className="row">
      <button className="pri" disabled={!t || !!reason || action.isPending}
        title={reason ?? "读取 wb 导出的 Parquet 结果表（导出/工作台结果）"}
        onClick={() => action.mutate({ kind: "run", task: "fin.import" })}>
        {busy ? `读取中 ${Math.round(run!.progress)}%` : "读取财务结果"}
      </button>
      {run?.status === "awaiting_confirm" && <Link to="/tasks">有警告等待确认 →</Link>}
      {action.error && <span className="err-text">{(action.error as Error).message}</span>}
    </span>
  );
}

function LastRunNote() {
  const { data: tasks } = useTasks();
  const last = tasks?.runs.find((r) => r.task === "fin.import");
  if (!last || last.status !== "failed") return null;
  return (
    <div className="banner err">
      <b>上次读取没有完成</b>
      <span>{last.message}{last.details.length ? `：${last.details.slice(0, 2).join("；")}` : ""}。当前数据仍是上一份。</span>
      <span className="sp"><Link to="/tasks">看日志 →</Link></span>
    </div>
  );
}

function paramNote(view: FinView, m: FinMeta["meta"]): string {
  const p = m.参数 ?? {};
  const pct = (v: unknown) => `${Math.round(Number(v) * 100)}%`;
  switch (view) {
    case "low":
      return `低估四项：PB < ${p.pb_max} · 净现金/总市值 ≥ ${pct(p.netcash_min)} · 预测股息率 ≥ ${pct(p.fdy_min)} · 预测PE 在 ${p.fpe_min}~${p.fpe_max} 倍；剔除 ST`;
    case "real":
      return `我的规则：L/E3(10%) ∈ [${p.my_le3_min}, ${p.my_le3_max}]，近 ${p.my_years} 年兑现率中位数 ≥ ${pct(p.my_real_med_min)} 且最差 ≥ ${pct(p.my_real_worst_min)}（至少 ${p.my_min_years} 年样本），业绩波动率 ≤ ${p.my_vol_max}。模板规则：动态PE ${p.tpl_pe_min}~${p.tpl_pe_max}、L/E3 ${p.tpl_le3_min}~${p.tpl_le3_max}、E1 ≥ ${p.tpl_e1e0_min}×E0、分歧度 ≤ ${pct(p.tpl_div_max)}`;
    case "narrative":
      return `市值反推终局利润 L：E1~E3 一致预期 → ${p.N} 年等比过渡 → 永续（g=${p.g}）；折现率 ${pct(p.r_low)} / ${pct(p.r_mid)} / ${pct(p.r_high)}；mode_mid 为空的不参与（含 ST）`;
    case "quarterly":
      return `最新报告期；外推/一致预期 > 105% 记为超预期，< 95% 记为不及预期。完成度 = YTD 归母 ÷ 当年一致预期`;
    case "pbroe": {
      const r = (m["PB-ROE"]?.参数 ?? {}) as Record<string, any>;
      return `样本池：${r.行业 ?? ""}，总市值 ≥ ${r["市值下限(亿)"] ?? ""} 亿；双低 = PB、ROE 都在自身历史 ${pct(r.分位阈值 ?? 0)} 分位以下（至少 ${r.最少月数 ?? ""} 个月样本）；调仓日每年 4/8/10 月末；档案建档后不再改写`;
    }
    case "chip": {
      const c = m.筹码?.参数 ?? {};
      return `占比 = 占总股本（A+H 合并）；主导资金 < ${c.dom_min ?? ""}% 记“无明显机构主导”，边际变动 < ${c.mar_min ?? ""}pct 记“无明显变动”；截至 ${m.筹码?.截至 ?? "-"}`;
    }
  }
}

// ---------------------------------------------------------------- 页面
export function Screen() {
  const [sp, setSp] = useSearchParams();
  const tab = (sp.get("tab") as FinView) || "low";
  const { data: s } = useSystemStatus();
  const app = s?.apps.find((a) => a.id === "screen");
  const meta = useFinMeta();
  const m = meta.data?.meta;
  const noData = meta.error instanceof ApiError && meta.error.status === 404;
  return (
    <div className="fin" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="ph">
        <div>
          <h1>财务筛选</h1>
          {m && (
            <div className="meta">
              <span>结果表生成 {m.generated_at?.slice(0, 16).replace("T", " ")}</span>
              <span>行情快照 {m.数据日期?.行情快照日 ?? "-"}</span>
              <span>一致预期 {m.数据日期?.一致预期日期 ?? "-"}</span>
              <span>财务最新报告期 {m.数据日期?.财务最新报告期 ?? "-"}</span>
              <span>PB-ROE 调仓日 {m["PB-ROE"]?.最近建档调仓日 ?? "-"}</span>
              {meta.data?.warnings.length ? <span className="pill a">{meta.data.warnings.length} 条警告</span> : null}
            </div>
          )}
        </div>
        <div className="fbar"><ImportButton /></div>
      </div>
      <DegradeBanner app={app} />
      <LastRunNote />
      {noData ? (
        <div className="card">
          <h3>还没有读取财务结果</h3>
          <p className="muted" style={{ margin: 0 }}>
            wb 生成工作台时会另外写出 <code>财务工作台\导出\工作台结果\</code>。在数据中心把这个目录登记为“财务工作台结果表”，再点右上角“读取财务结果”。
          </p>
        </div>
      ) : (
        <>
          <div className="tabs">
            {TABS.map((t) => (
              <button key={t.key} className={t.key === tab ? "on" : ""} onClick={() => setSp({ tab: t.key })}>{t.label}</button>
            ))}
          </div>
          {m && <ViewBody key={tab} view={tab} meta={m} />}
        </>
      )}
    </div>
  );
}

function ViewBody({ view, meta }: { view: FinView; meta: FinMeta["meta"] }) {
  const q = useFinView(view);
  if (q.isLoading) return <div className="card muted">读取中…</div>;
  if (q.error) return <div className="banner err">{(q.error as Error).message}</div>;
  if (!q.data) return null;
  if (view === "pbroe") return <PbRoe data={q.data} meta={meta} />;
  return <ListView view={view} data={q.data} meta={meta} />;
}

function colsFor(view: FinView, meta: FinMeta["meta"], data: ViewPayload): Col[] {
  const base = meta.基准年;
  const [y1, y2, y3] = meta["E1~E3年份"] ?? [];
  const head: Col[] = [{ key: "name", label: "股票", fmt: "text" }, { key: "sw_l1", label: "申万一级", fmt: "text" }];
  const mcap: Col = { key: "market_cap", label: "总市值(亿)", fmt: "yi", tip: "最近一次行情快照" };
  switch (view) {
    case "low":
      return [...head, mcap,
        { key: "PB", label: "PB", fmt: "x", tip: "总市值 ÷ 最新归母净资产" },
        { key: "净现金/总市值", label: "净现金/市值", fmt: "pct", tip: "货币资金+交易性金融资产−长期借款−应付债券；金融行业留空" },
        { key: "预测PE", label: `预测PE(${y1}E)`, fmt: "x", tip: "总市值 ÷ E1" },
        { key: "预测股息率", label: "预测股息率", fmt: "pct", tip: `E1 × ${base} 年分红率 ÷ 总市值` },
        { key: "股息率TTM", label: "股息率TTM", fmt: "pct" },
        { key: "命中_PB", label: "PB", fmt: "flag" }, { key: "命中_净现金", label: "净现金", fmt: "flag" },
        { key: "命中_预测股息率", label: "股息率", fmt: "flag" }, { key: "命中_预测PE", label: "预测PE", fmt: "flag" },
        { key: "低估命中数", label: "命中数", fmt: "int" },
        { key: "叙事类型", label: "叙事类型", fmt: "text" },
        { key: "L/E3_mid", label: "L/E3(10%)", fmt: "x" }, { key: "兑现率_中位数", label: "兑现率中位数", fmt: "pct" }];
    case "real":
      return [...head, { key: "商业模式", label: "商业模式", fmt: "text" }, mcap,
        { key: "动态PE", label: "动态PE", fmt: "x" },
        { key: "E0", label: `${base}A`, fmt: "yi" }, { key: "E1", label: `${y1}E`, fmt: "yi" },
        { key: "E2", label: `${y2}E`, fmt: "yi" }, { key: "E3", label: `${y3}E`, fmt: "yi" },
        { key: "分歧度", label: "分歧度", fmt: "pct" },
        { key: "L/E3_mid", label: "L/E3(10%)", fmt: "x" },
        { key: "兑现率_中位数", label: "兑现率中位数", fmt: "pct" }, { key: "兑现率_最差", label: "兑现率最差", fmt: "pct" },
        { key: "兑现率_样本年数", label: "样本年数", fmt: "int" }, { key: "业绩波动率", label: "业绩波动率", fmt: "x" },
        { key: "条件_L/E3", label: "L/E3", fmt: "flag" }, { key: "条件_兑现率", label: "兑现率", fmt: "flag" },
        { key: "条件_波动率", label: "波动率", fmt: "flag" }, { key: "兑现型_满足条件数", label: "满足数", fmt: "int" },
        { key: "兑现型_我的规则", label: "我的规则", fmt: "flag" }, { key: "兑现型_模板规则", label: "模板规则", fmt: "flag" },
        { key: "L/E3_兑现折扣", label: "L/E3兑现折扣后", fmt: "x" },
        ...(data.years ?? []).map((y) => ({ key: `兑现率${y}`, label: `兑现率${y}`, fmt: "pct" as const }))];
    case "narrative":
      return [...head, mcap,
        { key: "E0", label: `${base}A`, fmt: "yi" }, { key: "E1", label: `${y1}E`, fmt: "yi" },
        { key: "E3", label: `${y3}E`, fmt: "yi" }, { key: "动态PE", label: "动态PE", fmt: "x" },
        { key: "L_mid", label: "隐含L(10%)", fmt: "yi" },
        { key: "L/E3_low", label: "L/E3 8%", fmt: "x" }, { key: "L/E3_mid", label: "L/E3 10%", fmt: "x" },
        { key: "L/E3_high", label: "L/E3 12%", fmt: "x" }, { key: "L/E0", label: "L/E0", fmt: "x" },
        { key: "过渡期年化增速", label: "过渡期增速", fmt: "pct" },
        { key: "mode_mid", label: "求解", fmt: "text" }, { key: "叙事类型", label: "叙事类型", fmt: "text" },
        { key: "兑现型_模板规则", label: "模板规则", fmt: "flag" }];
    case "quarterly":
      return [...head, { key: "period", label: "报告期", fmt: "date" },
        { key: "单季营收", label: "单季营收", fmt: "yi" }, { key: "单季营收同比", label: "营收同比", fmt: "spct" },
        { key: "单季归母净利", label: "单季归母", fmt: "yi" }, { key: "单季归母同比", label: "归母同比", fmt: "spct" },
        { key: "YTD归母净利", label: "YTD归母", fmt: "yi" }, { key: "YTD归母同比", label: "YTD同比", fmt: "spct" },
        { key: "当年一致预期", label: "当年一致预期", fmt: "yi" }, { key: "完成度", label: "完成度", fmt: "pct" },
        { key: "去年同期完成度", label: "去年同期完成度", fmt: "pct" },
        { key: "剩余需完成", label: "剩余需完成", fmt: "yi" }, { key: "剩余期隐含同比", label: "剩余期隐含同比", fmt: "spct" },
        { key: "季节性外推全年", label: "外推全年", fmt: "yi" }, { key: "外推/一致预期", label: "外推/一致预期", fmt: "pct" },
        { key: "_beat", label: "判断", fmt: "text" }];
    case "chip":
      return [{ key: "name", label: "股票", fmt: "text" }, { key: "类型", label: "类型", fmt: "text" },
        { key: "sw_l1", label: "申万一级", fmt: "text" }, { key: "mcap_yi", label: "总市值(亿)", fmt: "yi" },
        { key: "币种", label: "币种", fmt: "text" }, { key: "主导资金", label: "主导资金", fmt: "text" },
        { key: "主导占比", label: "主导占比", fmt: "pct" }, { key: "第二大", label: "第二大", fmt: "text" },
        { key: "边际资金", label: "边际资金", fmt: "text" }, { key: "边际方向", label: "方向", fmt: "text" },
        { key: "边际变动", label: "边际变动", fmt: "pp" },
        ...["保险", "公募", "ETF", "外资", "南向"].map((c) => ({ key: c, label: c, fmt: "pct" as const })),
        { key: "A股报告期", label: "A股报告期", fmt: "date" }];
    default:
      return head;
  }
}

function ListView({ view, data, meta }: { view: FinView; data: ViewPayload; meta: FinMeta["meta"] }) {
  const [st, set] = useViewState(view);
  const pick = usePick();
  const covQ = useKbCoverage();
  const cov = covQ.data?.ok ? covQ.data.rows : undefined;
  const all = useMemo(() => {
    const rows = rowsOf(data);
    if (view === "quarterly") for (const r of rows) r._beat = beatTag(r["外推/一致预期"]);
    return withCoverage(rows, cov);
  }, [data, view, cov]);
  const inds = useMemo(() => industries(all), [all]);
  const mkey = view === "chip" ? "mcap_yi" : "market_cap";
  const periods = useMemo(() => (view === "quarterly" ? [...new Set(all.map((r) => String(r.period)))].sort().reverse() : []), [all, view]);
  const doms = useMemo(() => [...new Set(all.map((r) => r.主导资金).filter(Boolean).map(String))], [all]);
  const base = useMemo(() => {
    let r = applyFilter(all, st, mkey);
    if ((st.chips || view === "chip") && st.dom) r = r.filter((x) => x.主导资金 === st.dom);
    if (view === "low" && st.extra) r = r.filter((x) => Number(x.低估命中数) >= Number(st.extra));
    if (view === "real" && st.extra === "my") r = r.filter((x) => x.兑现型_我的规则 === 1);
    if (view === "real" && st.extra === "tpl") r = r.filter((x) => x.兑现型_模板规则 === 1);
    if (view === "real" && st.extra === "2") r = r.filter((x) => Number(x.兑现型_满足条件数) >= 2);
    if (view === "quarterly" && st.extra) r = r.filter((x) => String(x.period) === st.extra);
    if (view === "quarterly" && st.extra2) r = r.filter((x) => x._beat === st.extra2);
    if (view === "chip" && st.extra) r = r.filter((x) => x.边际资金 === st.extra);
    if (st.cov === "yes") r = r.filter((x) => x._cov);
    if (st.cov === "no") r = r.filter((x) => !x._cov);
    return r;
  }, [all, st, view, mkey]);
  const rows = useMemo(() => {
    const r = view === "narrative" && st.extra ? base.filter((x) => x.叙事类型 === st.extra) : base;
    return sortRows(r, st.sort.key, st.sort.dir);
  }, [base, st.extra, st.sort, view]);
  const base0 = colsFor(view, meta, data);
  const cols = [...base0.slice(0, 1), ...(cov ? [COV_COL] : []), ...base0.slice(1), ...(st.chips && view !== "quarterly" && view !== "chip" ? CHIP_COLS : [])];
  const label = `财务筛选 · ${TABS.find((t) => t.key === view)?.label}`;
  const dirty = st.q || st.ind || st.mcap || st.dom || st.extra || st.extra2 || st.cov || st.sort.key;
  return (
    <div className="card">
      <div className="fbar">
        <input type="search" placeholder="代码 / 简称" value={st.q} aria-label="搜索名单" onChange={(e) => set({ q: e.target.value })} />
        <select value={st.ind} aria-label="行业" onChange={(e) => set({ ind: e.target.value })}>
          <option value="">全部行业</option>
          {inds.map((i) => <option key={i}>{i}</option>)}
        </select>
        <select value={st.mcap} aria-label="总市值" onChange={(e) => set({ mcap: Number(e.target.value) })}>
          <option value={0}>总市值不限</option>
          {[50, 100, 200, 500, 1000].map((v) => <option key={v} value={v}>≥ {v} 亿</option>)}
        </select>
        {cov && (
          <select value={st.cov ?? ""} aria-label="覆盖" onChange={(e) => set({ cov: e.target.value })}>
            <option value="">覆盖不限</option>
            <option value="yes">只看已覆盖（老朋友）</option>
            <option value="no">只看未覆盖（新线索）</option>
          </select>
        )}
        {view === "low" && (
          <select value={st.extra} aria-label="命中数" onChange={(e) => set({ extra: e.target.value })}>
            <option value="">命中数不限</option>
            {[1, 2, 3, 4].map((v) => <option key={v} value={v}>命中 ≥ {v}</option>)}
          </select>
        )}
        {view === "real" && (
          <select value={st.extra} aria-label="规则" onChange={(e) => set({ extra: e.target.value })}>
            <option value="">全部</option>
            <option value="my">符合我的规则</option>
            <option value="tpl">符合模板规则</option>
            <option value="2">满足 ≥ 2 项</option>
          </select>
        )}
        {view === "quarterly" && (
          <>
            <select value={st.extra} aria-label="报告期" onChange={(e) => set({ extra: e.target.value })}>
              <option value="">全部报告期</option>
              {periods.map((p) => <option key={p}>{p}</option>)}
            </select>
            <select value={st.extra2} aria-label="判断" onChange={(e) => set({ extra2: e.target.value })}>
              <option value="">超预期 / 不及预期不限</option>
              <option>超预期</option>
              <option>符合预期</option>
              <option>不及预期</option>
            </select>
          </>
        )}
        {view !== "quarterly" && view !== "chip" && (
          <label className="row" style={{ fontSize: 13, gap: 4 }}>
            <input type="checkbox" checked={st.chips} onChange={(e) => set({ chips: e.target.checked, dom: e.target.checked ? st.dom : "" })} /> 加筹码列
          </label>
        )}
        {(st.chips || view === "chip") && (
          <select value={st.dom} aria-label="主导资金" onChange={(e) => set({ dom: e.target.value })}>
            <option value="">主导资金不限</option>
            {doms.map((d) => <option key={d}>{d}</option>)}
          </select>
        )}
        {view === "chip" && (
          <select value={st.extra} aria-label="边际资金" onChange={(e) => set({ extra: e.target.value })}>
            <option value="">边际资金不限</option>
            {["保险", "公募", "ETF", "外资", "南向", "无明显变动"].map((d) => <option key={d}>{d}</option>)}
          </select>
        )}
        {view === "narrative" && st.extra && (
          <button className="ghost" onClick={() => set({ extra: "" })}><span className="pill b">分档：{st.extra} ✕</span></button>
        )}
        {dirty ? <button className="ghost" onClick={() => set({ ...DEF, chips: st.chips })}>重置筛选</button> : null}
        <span className="sp" />
        <small>共 {rows.length.toLocaleString()} 只</small>
        <button onClick={() => download(`${label}_${meta.数据日期?.行情快照日 ?? ""}.csv`, toCsv(rows, [{ key: "code", label: "代码", fmt: "text" }, ...cols]))}>导出 CSV</button>
      </div>
      <div className="note">{paramNote(view, meta)} <span className="pill">参数只读 · 来自 wb 元信息</span></div>
      {view === "narrative" && <NarrChart rows={base} sel={st.extra} onPick={(n) => set({ extra: st.extra === n ? "" : n })} />}
      <PickBar view={view} pick={pick} />
      <FinTable pick={pick} rows={rows} cols={cols} sort={st.sort} onSort={(s) => set({ sort: s })} ctxLabel={label} ctxPath={`/screen?tab=${view}`}
        render={(k, r) => (k === "_cov" ? <CovCell r={r} cov={cov} /> : k === "_beat" && r._beat ? <span className={`pill ${r._beat === "超预期" ? "pos" : r._beat === "不及预期" ? "neg" : ""}`}>{String(r._beat)}</span> : undefined)} />
    </div>
  );
}

function NarrChart({ rows, sel, onPick }: { rows: Row[]; sel: string; onPick: (n: string) => void }) {
  const option = useMemo(() => {
    const cnt = NARR.map((n) => rows.filter((r) => r.叙事类型 === n).length);
    const teal = css("--teal"), line = css("--line"), soft = css("--soft");
    return {
      grid: { left: 40, right: 10, top: 16, bottom: 28 },
      tooltip: { trigger: "axis" },
      xAxis: { type: "category", data: NARR, axisLabel: { color: soft } },
      yAxis: { type: "value", axisLabel: { color: soft }, splitLine: { lineStyle: { color: line, type: "dashed" } } },
      series: [{ type: "bar", name: "家数", data: cnt.map((v, i) => ({ value: v, itemStyle: { color: !sel || NARR[i] === sel ? teal : line } })) }],
    };
  }, [rows, sel]);
  return (
    <div>
      <small className="muted">按叙事分档分布（点柱子筛选，再点一次取消）</small>
      <Chart option={option} height={200} onClick={(p: any) => p?.name && onPick(p.name)} />
    </div>
  );
}

// ---------------------------------------------------------------- PB-ROE
function PbRoe({ data, meta }: { data: ViewPayload; meta: FinMeta["meta"] }) {
  const [st, set] = useViewState("pbroe");
  const pick = usePick();
  const covQ = useKbCoverage();
  const cov = covQ.data?.ok ? covQ.data.rows : undefined;
  const all = useMemo(() => withCoverage(rowsOf(data), cov), [data, cov]);
  const funnel = useMemo(() => rowsOf(data.funnel), [data]);
  const latest = data.latest ?? null;
  const dates = useMemo(() => [...new Set(all.filter((r) => r.类型 === "调仓（已建档）").map((r) => String(r.调仓日)))].sort().reverse(), [all]);
  const hasLive = all.some((r) => String(r.类型).startsWith("实时监测"));
  const hasPending = all.some((r) => String(r.类型).includes("暂未建档"));
  const date = st.extra || latest || dates[0] || "";
  const grp = st.extra2 || "";
  let list: Row[];
  if (date === "live") list = all.filter((r) => String(r.类型).startsWith("实时监测"));
  else if (date === "pending") list = all.filter((r) => String(r.类型).includes("暂未建档"));
  else {
    list = all.filter((r) => r.类型 === "调仓（已建档）" && String(r.调仓日) === date);
    if (date === latest) list = list.concat(all.filter((r) => r.类型 === "上期入选、本期剔除"));
  }
  if (grp) list = list.filter((r) => String(r.组别).startsWith(grp) || (r.变动 === "剔除" && grp === "out"));
  const rows = sortRows(list, st.sort.key, st.sort.dir);
  const fun = funnel.find((f) => (date === "live" ? String(f.类型).startsWith("实时") : String(f.调仓日) === date && !String(f.类型).startsWith("实时")));
  const cols: Col[] = [
    { key: "name", label: "股票", fmt: "text" }, ...(cov ? [COV_COL] : []), { key: "sw_l1", label: "申万一级", fmt: "text" },
    { key: "组别", label: "组别", fmt: "text" }, { key: "变动", label: "相对上期", fmt: "text" },
    { key: "总市值", label: "总市值(亿)", fmt: "yi" }, { key: "PB", label: "PB", fmt: "x" },
    { key: "PB分位", label: "PB分位", fmt: "pct", tip: "月末 PB 在自身历史中的分位" },
    { key: "ROE_TTM", label: "ROE_TTM", fmt: "pct", tip: "TTM 归母净利 ÷ 近 5 个季末归母净资产均值" },
    { key: "ROE变化", label: "ROE变化", fmt: "pp" }, { key: "ROE分位", label: "ROE分位", fmt: "pct" },
    { key: "报告期", label: "ROE所用报告期", fmt: "date" },
  ];
  const label = `财务筛选 · PB-ROE ${date === "live" ? "实时监测" : date}`;
  const pb = meta["PB-ROE"];
  return (
    <>
      <div className="card">
        <div className="fbar">
          <label>调仓日{" "}
            <select value={date} onChange={(e) => set({ extra: e.target.value })}>
              {hasPending && <option value="pending">待建档（数据未齐）</option>}
              {dates.map((d) => <option key={d} value={d}>{d}{d === latest ? "（最近建档）" : ""}</option>)}
              {hasLive && <option value="live">实时监测</option>}
            </select>
          </label>
          <div className="seg">
            {[["", "全部"], ["B", "B 组"], ["C", "C 组"]].map(([v, l]) => (
              <button key={v} className={grp === v ? "on" : ""} onClick={() => set({ extra2: v })}>{l}</button>
            ))}
          </div>
          <span className={`pill ${date === "live" || date === "pending" ? "a" : "t"}`}>{date === "live" ? "实时监测（非调仓日，仅供跟踪）" : date === "pending" ? "数据未齐，暂未建档" : "已建档 · 不再改写"}</span>
          <span className="sp" />
          <small>共 {rows.length} 只</small>
          <button onClick={() => download(`${label}.csv`, toCsv(rows, [{ key: "code", label: "代码", fmt: "text" }, ...cols]))}>导出 CSV</button>
        </div>
        <div className="note">
          {date === latest && pb?.本期变动 ? `本期变动：${pb.本期变动}（相对上期 ${pb.相对上期}）。` : ""}
          {paramNote("pbroe", meta)} <span className="pill">参数只读 · 来自 wb 元信息</span>
        </div>
        <PickBar view="pbroe" pick={pick} />
        <FinTable pick={pick} rows={rows} cols={cols} sort={st.sort} onSort={(s) => set({ sort: s })} ctxLabel={label} ctxPath="/screen?tab=pbroe"
          render={(k, r) => (k === "_cov" ? <CovCell r={r} cov={cov} /> : undefined)} />
      </div>
      <div className="grid g2">
        <div className="card">
          <div className="ch"><h3>本期漏斗</h3><small>{date === "live" ? "实时监测" : date}</small></div>
          {fun ? (
            <div className="funnel">
              {([["样本池", "样本池"], ["历史样本足够", "历史样本足够"], ["PB 低分位", "PB低分位"], ["ROE 低分位", "ROE低分位"], ["资本变动剔除", "资本变动剔除"], ["双低", "双低"], ["B 组", "B组"], ["C 组", "C组"]] as const).map(([l, k]) => {
                const v = Number(fun[k] ?? 0), n = Number(fun.样本池 || 1);
                return (
                  <div key={k}><span>{l}</span><div className="bar"><i className={grp && l === `${grp} 组` ? "hl" : ""} style={{ width: `${Math.max(2, (v / n) * 100)}%` }} /></div><b>{v}</b></div>
                );
              })}
              <small className="muted">ROE 覆盖率 {fmt(fun.ROE覆盖率, "pct")} · 行情快照 {fmt(fun.行情快照日, "date")} · {String(fun.建档状态 ?? "")} {fun.当前重算与档案对比 ? `· 当前重算与档案对比：${fun.当前重算与档案对比}` : ""}</small>
            </div>
          ) : <small className="muted">这一期没有漏斗记录</small>}
        </div>
        <div className="card">
          <div className="ch"><h3>PB 分位 vs ROE 分位</h3><small>点击点进入个股页</small></div>
          <Scatter rows={list.filter((r) => r.变动 !== "剔除")} th={Number((pb?.参数 as any)?.分位阈值 ?? 0.3)} label={label} />
        </div>
      </div>
    </>
  );
}

function Scatter({ rows, th, label }: { rows: Row[]; th: number; label: string }) {
  const setCtx = useListCtx((s) => s.setCtx);
  const option = useMemo(() => {
    const soft = css("--soft"), line = css("--line");
    const ax = (name: string) => ({ type: "value", name, min: 0, max: 1, axisLabel: { color: soft, formatter: (v: number) => `${Math.round(v * 100)}%` }, splitLine: { lineStyle: { color: line, type: "dashed" } }, nameTextStyle: { color: soft } });
    const pt = (g: string) => rows.filter((r) => String(r.组别).startsWith(g)).map((r) => [r.PB分位, r.ROE分位, r.name, r.code]);
    return {
      grid: { left: 50, right: 20, top: 30, bottom: 40 },
      legend: { top: 0, right: 0, textStyle: { color: soft } },
      tooltip: { trigger: "item", formatter: (p: any) => `${p.data[2]}<br>PB分位 ${(p.data[0] * 100).toFixed(0)}% · ROE分位 ${(p.data[1] * 100).toFixed(0)}%` },
      xAxis: ax("PB 分位"),
      yAxis: ax("ROE 分位"),
      series: [
        { name: "B 组", type: "scatter", symbolSize: 11, data: pt("B"), itemStyle: { color: css("--c1") },
          markArea: { silent: true, itemStyle: { color: "rgba(127,127,127,0.06)" }, data: [[{ xAxis: 0, yAxis: 0 }, { xAxis: th, yAxis: th }]] } },
        { name: "C 组", type: "scatter", symbolSize: 9, data: pt("C"), itemStyle: { color: css("--c2") } },
      ],
    };
  }, [rows, th]);
  const nav = useNavigate();
  return <Chart option={option} height={300} onClick={(p: any) => {
    if (!p?.data?.[3]) return;
    setCtx({ label, path: "/screen?tab=pbroe", codes: rows.map((r) => String(r.code)) });
    nav(`/stock/${encodeURIComponent(String(p.data[3]))}`);
  }} />;
}
