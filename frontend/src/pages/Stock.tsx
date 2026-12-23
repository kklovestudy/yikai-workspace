/* eslint-disable @typescript-eslint/no-explicit-any */
// 个股一页通：估值与筛选命中、PB 历史分位、财务序列、兑现率、PB-ROE 记录、筹码结构，
// “研究”标签是研究知识库的公司档案（M3，Obsidian 一页纸 + 边际变化）。
// 从名单进来时有“返回列表”和上一只 / 下一只（快捷键 [ ]）。行情与当日估值来自公网取数（mkt.*），
// 港股按 HKD/CNY 把人民币 EPS 换成港元算 PE；“研究”标签下面列出文档库里这家公司的纪要与研报。股票池在后续版本接入。
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ApiError } from "../api/client";
import { rowsOf, useStock, useValuation, type Pivot, type Row, type StockPayload, type WindowStat } from "../api/fin";
import { Chart } from "../board/Chart";
import { KbCompany } from "../components/KbProfile";
import { DataDates } from "../components/DataDates";
import { CompanyDocs } from "../components/Docs";
import { StockReport } from "../components/Reports";
import { QuoteCard, type PriceOverlay } from "../components/Quote";
import { useKbCompany, type CompanyPayload } from "../api/kb";
import { dirClass, dirText, priceText, ratingClass, targetText, upsideText } from "../lib/kb";
import { fmt, type Fmt } from "../lib/fin";
import { sourceName } from "../lib/provenance";
import { useListCtx } from "../store/listctx";

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
}

const TABS = [
  ["overview", "概览"],
  ["fin", "财务"],
  ["chip", "筹码结构"],
  ["res", "研究"],
] as const;
type Tab = (typeof TABS)[number][0];

/** 研究锚点：评级挂在本页代码上的那份优先，其次第一份。 */
function primaryProfile(kb: CompanyPayload | undefined, code: string) {
  const ps = kb?.profiles ?? [];
  return ps.find((p) => p.code === code) ?? ps[0];
}

function overlayOf(kb: CompanyPayload | undefined, code: string): PriceOverlay | undefined {
  const p = primaryProfile(kb, code);
  if (!p && !kb?.timeline.length) return undefined;
  const f = p?.target_factor || 1;
  return {
    // 走势图是不复权价，目标价线画折算到最新口径的值；折算不了就不画，原因在 blocked
    target: p && p.target_mid != null ? { mid: p.target_mid / f, low: p.target_low == null ? null : p.target_low / f, high: p.target_high == null ? null : p.target_high / f, currency: p.currency, raw: `${targetText(p)} ${p.currency}`, blocked: p.target_blocked ? p.upside_note : "" } : null,
    rating: p?.rating || p?.rating_raw || "",
    ratingDate: p?.rating_date ?? "",
    changes: (kb?.timeline ?? []).filter((c) => c.date).map((c) => ({ date: c.date, direction: c.direction, title: c.title })),
  };
}

export function Stock() {
  const { code = "" } = useParams();
  const nav = useNavigate();
  const ctx = useListCtx((s) => s.ctx);
  const q = useStock(code);
  const [sp] = useSearchParams();
  const [tab, setTab] = useState<Tab>(() => (TABS.find(([k]) => k === sp.get("tab"))?.[0] ?? "overview") as Tab);
  const kb = useKbCompany(code);
  const kbName = kb.data?.profiles[0]?.company ?? kb.data?.timeline[0]?.company;
  const pageCode = q.data?.security.code ?? code;
  const overlay = useMemo(() => overlayOf(kb.data, pageCode), [kb.data, pageCode]);
  const inCtx = ctx && ctx.codes.includes(code) ? ctx : null;
  const idx = inCtx ? inCtx.codes.indexOf(code) : -1;
  const move = (d: number) => {
    if (!inCtx) return;
    const n = inCtx.codes[idx + d];
    if (n) nav(`/stock/${encodeURIComponent(n)}`);
  };
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t && (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA")) return;
      if (e.key === "[") move(-1);
      if (e.key === "]") move(1);
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  });
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [code]);

  if (q.error) {
    const msg = q.error instanceof ApiError && q.error.status === 404 ? q.error.message : (q.error as Error).message;
    // 没读财务结果时，研究档案照常能看
    return (
      <div className="fin" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
        <div className="card"><h2 style={{ margin: 0 }}>{kbName ?? code} <small className="muted">{code}</small></h2><div className="banner warn">{msg}</div></div>
        <ResearchBrief kb={kb.data} code={code} onOpen={() => undefined} />
        <DataDates code={code} profile={primaryProfile(kb.data, code)} />
        <QuoteCard code={code} overlay={overlay} />
        <KbCompany code={code} />
        <CompanyDocs code={code} name={kbName} />
      </div>
    );
  }
  const d = q.data;
  return (
    <div className="fin" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {inCtx && (
        <div className="navbar">
          <Link to={inCtx.path}>← 返回 {inCtx.label}</Link>
          <span className="sp" />
          <button disabled={idx <= 0} title="快捷键 [" onClick={() => move(-1)}>上一只</button>
          <small>{idx + 1} / {inCtx.codes.length}</small>
          <button disabled={idx >= inCtx.codes.length - 1} title="快捷键 ]" onClick={() => move(1)}>下一只</button>
          <small className="muted">快捷键 [ ]</small>
        </div>
      )}
      {!d ? <div className="card muted">读取中…</div> : (
        <>
          <Head d={d} kbName={kbName} />
          <ResearchBrief kb={kb.data} code={code} onOpen={() => setTab("res")} />
          <DataDates code={pageCode} d={d} profile={primaryProfile(kb.data, pageCode)} />
          <div className="tabs">
            {TABS.map(([k, l]) => (
              <button key={k} className={k === tab ? "on" : ""} onClick={() => setTab(k)}>{l}{k === "res" && kb.data?.profiles[0]?.rating ? <small> {kb.data.profiles[0].rating}</small> : null}</button>
            ))}
          </div>
          {tab === "overview" && <Overview d={d} overlay={overlay} />}
          {tab === "fin" && <Fin d={d} />}
          {tab === "chip" && <Chip d={d} />}
          {tab === "res" && (
            <>
              <KbCompany code={code} />
              <CompanyDocs code={code} name={d.security.name || kbName} industry={d.security.sw_l1 ?? undefined} />
            </>
          )}
        </>
      )}
    </div>
  );
}

/** asof：这个数字按哪天的数据算，直接写在下面，不用悬停。 */
function Kpi({ v, label, tip, asof }: { v: string; label: string; tip?: string; asof?: string }) {
  return <div className="kpi" title={tip || undefined}><b>{v}</b><span>{label}</span>{asof && <small className="muted">{asof}</small>}</div>;
}

function Head({ d, kbName }: { d: StockPayload; kbName?: string }) {
  const s = d.security, m = d.main;
  const date = d.meta.数据日期?.行情快照日;
  const lv = d.live;
  // 有最新收盘就按收盘联动，悬停看 wb 快照原值；没有行情时仍显示快照
  const pick = (k: "market_cap" | "PB" | "动态PE" | "预测股息率") => (lv && lv[k] != null ? lv[k] : (m?.[k] as number | null));
  const snapTip = (k: string, f: Fmt) => (lv ? `wb 快照 ${date ?? "-"}：${fmt(m?.[k] as any, f)}` : "");
  const basis = lv && !lv.fallback ? `${lv.date} 收盘联动` : `快照 ${date ?? "-"}`;
  const withE = `${basis} · 预期 ${d.meta.数据日期?.一致预期日期 ?? "日期未知"}`;
  const pair = s.market === "A" ? s.hk_code : s.a_code;
  return (
    <div className="card qhead">
      <div className="kpis">
        <div>
          <h1>{s.name || kbName || s.code}<small>{s.code}</small></h1>
          <div className="meta" style={{ marginTop: 4 }}>
            {s.sw_l1 && <span>{s.sw_l1}</span>}
            <span>{s.market === "HK" ? "港股 · HKD" : "A股 · CNY"}</span>
            {m && <StockReport code={s.code} />}
            {pair && <span>A+H 关联：<Link to={`/stock/${encodeURIComponent(pair)}`}>{pair}</Link></span>}
          </div>
        </div>
        {m ? (
          <>
            <Kpi v={fmt(pick("market_cap"), "yi")} label="总市值(亿)" asof={basis} tip={snapTip("market_cap", "yi")} />
            <Kpi v={fmt(pick("PB"), "x")} label="PB（总市值 ÷ 最新归母净资产）" asof={basis} tip={snapTip("PB", "x")} />
            <Kpi v={fmt(pick("动态PE"), "x1")} label={`动态PE（÷ ${d.meta["E1~E3年份"]?.[0] ?? ""}E）`} asof={withE} tip={snapTip("动态PE", "x1")} />
            <Kpi v={fmt(pick("预测股息率"), "pct")} label="预测股息率" asof={withE} tip={snapTip("预测股息率", "pct")} />
            <Kpi v={String(m.叙事类型 || "-")} label={`叙事类型 · L/E3 ${fmt(m["L/E3"], "x")}`} asof={`快照 ${date ?? "-"}`} />
          </>
        ) : (
          <small className="muted">{s.market === "HK" ? "纯港股不在财务工作台结果表里：财务序列和一致预期 PE 等二期接入财务数据库后补上；现在可看行情与公网 PE-TTM、筹码结构和研究一页纸。" : "财务工作台结果表里没有这只股票。"}</small>
        )}
      </div>
      {d.hits.length > 0 && (
        <div className="fbar" style={{ fontSize: 13 }}>
          <small>筛选命中</small>
          {d.hits.map((h, i) => (
            <Link key={i} to={`/screen?tab=${h.view}`}><span className="pill t">{h.label} · {h.detail}</span></Link>
          ))}
        </div>
      )}
      {m && (lv ? (
        lv.fallback || lv.ratio == null ? (
          <small style={{ color: "var(--amber)" }} title={lv.process}>
            这一栏沿用 wb 行情快照（{date ?? "-"}），没有按最新收盘联动：{lv.notes.join("；")}
          </small>
        ) : (
          <small className="muted" title={lv.process}>
            总市值、PB、动态PE、预测股息率按 {lv.date} 收盘相对 wb 行情快照（{date ?? "-"}）调整，总市值变化 {((lv.ratio - 1) * 100).toFixed(1)}%
            {lv.share_ratio == null ? "（假设总股本不变）" : Math.abs(lv.share_ratio - 1) < 0.005 ? "（已核对总股本未变）" : "（含总股本变化）"}
            ，和下面“行情与当日估值”同一天；悬停数字看快照原值，悬停这行看算法。财务筛选名单仍按快照。{lv.notes.join("；")}
          </small>
        )
      ) : (
        <small className="muted">这一栏来自 wb 最近一次行情快照（{date ?? "-"}），和财务筛选页一致；还没有{s.a_code && s.market === "HK" ? ` A 股 ${s.a_code} ` : "这只股票"}的每日行情，取数后会按最新收盘联动。</small>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- 概览
function PctBlock({ w, title }: { w: WindowStat; title: string }) {
  return (
    <div>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <b>{title}</b>
        <small>{w.freq === "M" ? "月度" : "季度"} · {w.points} 个点 · {w.start} 起</small>
      </div>
      {w.percentile != null ? (
        <>
          <div className="pctbar"><i style={{ left: `${Math.min(99, w.percentile * 100)}%` }} /></div>
          <small>当前 PB {fmt(w.current, "x")} · 分位 <b>{(w.percentile * 100).toFixed(0)}%</b> · 区间 {fmt(w.min, "x")} ~ {fmt(w.max, "x")} · 中位数 {fmt(w.median, "x")}</small>
        </>
      ) : <small className="muted">{w.note}</small>}
    </div>
  );
}

function Valuation({ code }: { code: string }) {
  const v = useValuation(code);
  const [win, setWin] = useState<"5y" | "all">("5y");
  const option = useMemo(() => {
    if (!v.data || !v.data.ok) return null;
    const soft = css("--soft"), line = css("--line");
    return {
      grid: { left: 44, right: 16, top: 16, bottom: 28 },
      tooltip: { trigger: "axis" },
      xAxis: { type: "category", data: v.data.series.map((p) => p[0]), axisLabel: { color: soft } },
      yAxis: { type: "value", scale: true, axisLabel: { color: soft }, splitLine: { lineStyle: { color: line, type: "dashed" } } },
      series: [{ type: "line", name: "PB", data: v.data.series.map((p) => +p[1].toFixed(3)), showSymbol: false, lineStyle: { color: css("--c1"), width: 1.6 } }],
    };
  }, [v.data]);
  if (v.isLoading) return <div className="card"><h3>历史估值分位</h3><small className="muted">读取财务数据库…</small></div>;
  const data = v.data;
  return (
    <div className="card">
      <div className="ch">
        <h3>历史估值分位（PB）</h3>
        {data?.ok && (
          <div className="seg">
            <button className={win === "5y" ? "on" : ""} onClick={() => setWin("5y")}>近 5 年</button>
            <button className={win === "all" ? "on" : ""} onClick={() => setWin("all")}>全部历史</button>
          </div>
        )}
      </div>
      {!data || !data.ok ? (
        <div className="banner info"><span>{data && !data.ok ? data.reason : "财务数据库暂不可用"}</span></div>
      ) : (
        <>
          <PctBlock w={data.windows[win]} title={win === "5y" ? "近 5 年" : "全部历史"} />
          {option && <Chart option={option} height={220} />}
          <small className="muted">来源：财务数据库（只读）· {data.source}；当前值为 wb 最近一次行情快照的 PB（{data.current_date ?? "-"}）。PE 分位不做（库里没有历史 PE 快照）。</small>
        </>
      )}
    </div>
  );
}

function Overview({ d, overlay }: { d: StockPayload; overlay?: PriceOverlay }) {
  const m = d.main, qt = d.quarterly;
  const [y1, y2, y3] = d.meta["E1~E3年份"] ?? [];
  const kv = (label: string, v: unknown, f: Fmt) => <><dt>{label}</dt><dd>{fmt(v as any, f)}</dd></>;
  return (
    <div className="grid g2">
      <QuoteCard code={d.security.code} overlay={overlay} />
      {d.security.market === "A" || d.security.a_code ? <Valuation code={d.security.a_code || d.security.code} /> : (
        <div className="card"><h3>历史估值分位</h3><div className="banner info"><span>财务数据库里没有港股，只显示 A 股的估值分位。</span></div></div>
      )}
      {m && (
        <div className="card">
          <h3>估值 · 叙事 · 兑现</h3>
          <dl className="kv2">
            {kv(`E0 ${d.meta.基准年}A`, m.E0, "yi")}
            <dt>E1–E3（{y1}–{y3}E）</dt>
            <dd>{[m.E1, m.E2, m.E3].map((x) => fmt(x, "yi")).join(" / ")} 亿</dd>
            {kv("分歧度", m.分歧度, "pct")}
            {kv("杜邦类型", m.杜邦类型 ?? null, "text")}
            {kv("适用折现率", m.折现率 ?? null, "pct")}
            {kv("隐含L（亿）", m.L, "yi")}
            {kv("L/E3", m["L/E3"], "x")}
            <dt>L/E3（8/10/12%）</dt>
            <dd>{[m["L/E3_low"], m["L/E3_mid"], m["L/E3_high"]].map((x) => fmt(x, "x")).join(" / ")}</dd>
            {kv("过渡期年化增速", m.过渡期年化增速, "pct")}
            {kv("兑现率中位数 / 最差", null, "text")}
            <dd style={{ gridColumn: 2, marginTop: -22 }}>{fmt(m.兑现率_中位数, "pct")} / {fmt(m.兑现率_最差, "pct")}（{fmt(m.兑现率_样本年数, "int")} 年）</dd>
            {kv("业绩波动率", m.业绩波动率, "x")}
            {kv("净现金/总市值", m["净现金/总市值"], "pct")}
            {kv("股息率TTM", m.股息率TTM, "pct")}
            {kv("低估命中数", m.低估命中数, "int")}
          </dl>
          <small className="muted">口径与 wb《工作台.xlsx》个股档案一致；E 为一致预期（亿元）。这张卡按 wb 行情快照 {d.meta.数据日期?.行情快照日 ?? "日期未知"}、一致预期 {d.meta.数据日期?.一致预期日期 ?? "日期未知"} 计算，不随收盘联动。{y2 ? "" : ""}</small>
        </div>
      )}
      {qt && (
        <div className="card">
          <div className="ch"><h3>季报跟踪</h3><small>报告期 {fmt(qt.period, "date")}</small></div>
          <dl className="kv2">
            {kv("单季营收同比", qt.单季营收同比, "spct")}
            {kv("单季归母同比", qt.单季归母同比, "spct")}
            {kv("YTD 归母（亿）", qt.YTD归母净利, "yi")}
            {kv("当年一致预期（亿）", qt.当年一致预期, "yi")}
            {kv("完成度 / 去年同期", null, "text")}
            <dd style={{ gridColumn: 2, marginTop: -22 }}>{fmt(qt.完成度, "pct")} / {fmt(qt.去年同期完成度, "pct")}</dd>
            {kv("外推/一致预期", qt["外推/一致预期"], "pct")}
            {kv("往年外推误差", qt["外推误差"] ?? null, "pct")}
            {kv("剩余期隐含同比", qt.剩余期隐含同比, "spct")}
          </dl>
        </div>
      )}
      <PbRoeCard d={d} />
    </div>
  );
}

function PbRoeCard({ d }: { d: StockPayload }) {
  const rows = rowsOf(d.pbroe);
  if (!rows.length) return null;
  return (
    <div className="card">
      <div className="ch"><h3>PB-ROE 选股记录</h3><small>{rows.length} 条</small></div>
      <div className="tw" style={{ maxHeight: 280 }}>
        <table className="ft">
          <thead><tr><th className="nos">调仓日</th><th className="l nos">类型</th><th className="l nos">组别</th><th className="l nos">相对上期</th><th className="nos">PB分位</th><th className="nos">ROE_TTM</th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}><td>{fmt(r.调仓日, "date")}</td><td className="l">{String(r.类型)}</td><td className="l">{String(r.组别)}</td><td className="l">{String(r.变动 ?? "")}</td><td>{fmt(r.PB分位, "pct")}</td><td>{fmt(r.ROE_TTM, "pct")}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- 财务
function PivotTable({ p }: { p: Pivot }) {
  const label = (s: string) => (p.periods.length && s.endsWith("12-31") && p.periods.every((x) => x.endsWith("12-31")) ? s.slice(0, 4) : `${s.slice(0, 4)}Q${Math.round(Number(s.slice(5, 7)) / 3)}`);
  return (
    <div className="tw" style={{ maxHeight: "none" }}>
      <table className="ft">
        <thead><tr><th className="l nos">项目</th>{p.periods.map((x) => <th key={x} className="nos">{label(x)}</th>)}</tr></thead>
        <tbody>
          {p.items.map((it) => (
            <tr key={it.item}><td>{it.item}</td>{it.values.map((v, i) => <td key={i}>{fmt(v, it.pct ? "pct" : "yi")}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Fin({ d }: { d: StockPayload }) {
  const [fq, setFq] = useState<"年" | "季">("年");
  const p = fq === "年" ? d.annual : d.quarters;
  const option = useMemo(() => {
    const soft = css("--soft"), line = css("--line");
    const pick = (n: string) => p.items.find((x) => x.item === n)?.values ?? [];
    const lab = p.periods.map((s) => (fq === "年" ? s.slice(0, 4) : `${s.slice(2, 4)}Q${Math.round(Number(s.slice(5, 7)) / 3)}`));
    const a = fq === "年" ? ["营业总收入", "归母净利润"] : ["单季营收", "单季归母净利"];
    return {
      grid: { left: 50, right: 50, top: 30, bottom: 28 },
      legend: { top: 0, textStyle: { color: soft } },
      tooltip: { trigger: "axis" },
      xAxis: { type: "category", data: lab, axisLabel: { color: soft } },
      yAxis: [
        { type: "value", name: "亿元", axisLabel: { color: soft }, splitLine: { lineStyle: { color: line, type: "dashed" } }, nameTextStyle: { color: soft } },
        { type: "value", name: "%", axisLabel: { color: soft }, splitLine: { show: false }, nameTextStyle: { color: soft } },
      ],
      series: [
        { type: "bar", name: a[0], data: pick(a[0]), itemStyle: { color: css("--c1") } },
        { type: "bar", name: a[1], data: pick(a[1]), itemStyle: { color: css("--c2") } },
        ...(fq === "年" ? [{ type: "line", name: "ROE %", yAxisIndex: 1, data: pick("ROE(期末)").map((v) => (v == null ? null : +(v * 100).toFixed(2))), lineStyle: { color: css("--ink") } }] : []),
      ],
    };
  }, [p, fq]);
  const real = rowsOf(d.realisation);
  if (!d.main && !p.items.length) return <div className="card"><div className="banner info">财务工作台结果表不覆盖这只股票（港股财务序列在二期接入财务数据库后显示）。</div></div>;
  return (
    <>
      <div className="card">
        <div className="ch">
          <h3>财务序列</h3>
          <div className="seg">
            {(["年", "季"] as const).map((f) => <button key={f} className={f === fq ? "on" : ""} onClick={() => setFq(f)}>{f === "年" ? "年度" : "最近 12 个单季"}</button>)}
          </div>
          <small>单位：亿元，比率为 % · 来源：财务工作台结果表·财务序列（{d.meta.generated_at?.slice(0, 10)}）</small>
        </div>
        {p.items.length ? <><Chart option={option} height={260} /><PivotTable p={p} /></> : <small className="muted">没有数据</small>}
      </div>
      {real.length > 0 && (
        <div className="card">
          <h3>兑现率明细</h3>
          <div className="tw" style={{ maxHeight: "none" }}>
            <table className="ft">
              <thead><tr><th className="nos">年度</th><th className="nos">预期截止日</th><th className="nos">Q1末一致预期</th><th className="nos">全年实际</th><th className="nos">兑现率</th><th className="l nos">预期来源</th></tr></thead>
              <tbody>
                {real.map((r: Row) => (
                  <tr key={String(r.y)}><td>{String(r.y)}</td><td>{fmt(r.asof_date, "date")}</td><td>{fmt(r.e_q1, "yi")}</td><td>{fmt(r.act, "yi")}</td><td>{fmt(r.ratio, "pct")}</td><td className="l"><small>{String(r.source)}</small></td></tr>
                ))}
              </tbody>
            </table>
          </div>
          <small className="muted">兑现率 = 全年实际归母净利 ÷ 当年 3 月末一致预期。</small>
        </div>
      )}
    </>
  );
}

// ---------------------------------------------------------------- 筹码
const CATS = ["保险", "公募", "ETF", "外资", "南向"];

function Chip({ d }: { d: StockPayload }) {
  const c = d.chip;
  const ser = useMemo(() => rowsOf(c?.series), [c]);
  const option = useMemo(() => {
    if (!ser.length) return null;
    const soft = css("--soft"), line = css("--line");
    const periods = [...new Set(ser.map((r) => String(r.period)))].sort().slice(-12);
    const colors = ["--c1", "--c2", "--c3", "--c4", "--c5"].map(css);
    return {
      grid: { left: 50, right: 16, top: 30, bottom: 28 },
      legend: { top: 0, textStyle: { color: soft } },
      tooltip: { trigger: "axis", valueFormatter: (v: number) => (v == null ? "-" : `${(v * 100).toFixed(2)}%`) },
      xAxis: { type: "category", data: periods, axisLabel: { color: soft } },
      yAxis: { type: "value", axisLabel: { color: soft, formatter: (v: number) => `${(v * 100).toFixed(0)}%` }, splitLine: { lineStyle: { color: line, type: "dashed" } } },
      series: CATS.map((k, i) => ({
        type: "line", name: k, showSymbol: false, lineStyle: { color: colors[i] }, itemStyle: { color: colors[i] },
        data: periods.map((p) => ser.find((r) => r.类别 === k && String(r.period) === p)?.占比 ?? null),
      })).filter((s) => s.data.some((v) => v != null)),
    };
  }, [ser]);
  if (!c) return <div className="card"><div className="banner info">不在筹码样本（样本为 A 股总市值 ≥ 200 亿、港股通 ≥ 200 亿港元）。</div></div>;
  const m = c.main;
  const holders = rowsOf(c.holders);
  return (
    <>
      {d.security.market === "HK" && d.security.a_code && <div className="banner info">A+H 公司筹码按 A 股代码 {d.security.a_code} 汇总，H 股代码同样可以找到。</div>}
      <div className="g4">
        <div className="card kpi"><span>主导资金</span><b>{String(m.主导资金 ?? "-")}</b><span>占总股本 {fmt(m.主导占比, "pct")}{m.第二大 ? ` · 第二大 ${m.第二大}` : ""}</span></div>
        <div className="card kpi"><span>边际资金</span><b>{String(m.边际资金 ?? "-")} {String(m.边际方向 ?? "")}</b><span>最近一季变动 {fmt(m.边际变动, "pp")}</span></div>
        <div className="card kpi"><span>A股报告期</span><b>{fmt(m.A股报告期, "date")}</b><span>南向季末 {fmt(m.南向季末, "date")}</span></div>
        <div className="card kpi"><span>其他明显变动</span><b style={{ fontSize: 15 }}>{String(m.其他明显变动 || "无")}</b><span>达到阈值的变动（pct）</span></div>
      </div>
      {option && (
        <div className="card">
          <div className="ch"><h3>各类资金占比走势</h3><small>占总股本，季末</small></div>
          <Chart option={option} height={300} />
        </div>
      )}
      {holders.length > 0 && (
        <div className="card">
          <div className="ch"><h3>前十大流通股东</h3><small>报告期 {fmt(holders[0].报告期, "date")}</small></div>
          <div className="tw" style={{ maxHeight: "none" }}>
            <table className="ft">
              <thead><tr><th className="nos">名次</th><th className="l nos">股东</th><th className="l nos">资金性质</th><th className="nos">占总股本</th><th className="nos">持股(万股)</th><th className="nos">持股市值(亿)</th><th className="l nos">增减持</th></tr></thead>
              <tbody>
                {holders.map((r) => (
                  <tr key={String(r.名次)}><td>{String(r.名次)}</td><td className="l">{String(r.股东)}</td><td className="l">{String(r.资金性质 ?? "")}</td><td>{fmt(r.占总股本, "pct")}</td><td>{fmt(r["持股(万股)"], "yi")}</td><td>{fmt(r["持股市值(亿元)"], "x1")}</td><td className="l">{String(r.增减持 ?? "")}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}

// ---------------------------------------------------------------- 首屏研究结论
/** 首屏就看到判断：评级、目标价、空间、最近一条边际变化、下一个催化剂和待核查数；细节在“研究”标签。 */
function ResearchBrief({ kb, code, onOpen }: { kb?: CompanyPayload; code: string; onOpen: () => void }) {
  const p = primaryProfile(kb, code);
  const last = kb?.timeline[0];
  if (!p && !last) return null;
  const today = new Date().toISOString().slice(0, 10);
  const next = (p?.catalysts ?? [])
    .filter((c) => !c.overdue && (c.due || c.start) && (c.due || c.start) >= today)
    .sort((a, b) => (a.start || a.due).localeCompare(b.start || b.due))[0];
  return (
    <div className="card kb resbrief">
      <div className="row" style={{ gap: 16, flexWrap: "wrap", alignItems: "center" }}>
        {p ? (
          <>
            <span className={`pill ${ratingClass(p.rating)}`} style={{ fontSize: 15 }}>{p.rating || p.rating_raw || "未评级"}</span>
            <span><small className="muted">目标价 </small><b>{p.target_raw ? `${targetText(p)} ${p.currency}` : "-"}</b></span>
            <span title={p.price_date ? `${p.price_date} · ${p.price_source ?? ""}` : p.upside_note}><small className="muted">现价 </small>{priceText(p.price, p.price_currency)}</span>
            <span title={p.upside_note}><small className="muted">距目标价 </small><b>{upsideText(p.upside, p.upside_note)}</b></span>
            {p.rating_date && <small className="muted">评级于 {p.rating_date}</small>}
            {p.anchor_note && <small className="muted">{p.anchor_note}</small>}
            {p.price_date && <small className="muted">现价 {p.price_date} · {sourceName(p.price_source)}</small>}
          </>
        ) : <span className="muted">只有边际变化、没有公司主页（未评级）</span>}
        <button className="ghost" style={{ marginLeft: "auto" }} onClick={onOpen}>研究详情 →</button>
      </div>
      <div className="row" style={{ gap: 16, flexWrap: "wrap", fontSize: 13 }}>
        {last && (
          <span>
            <small className="muted">最近边际变化 </small>{last.date}{" "}
            <span className={`pill ${dirClass(last.direction)}`} title={last.direction_raw}>{dirText(last.direction, last.direction_raw)}</span> {last.title}
          </span>
        )}
        {next && <span><small className="muted">下一个催化剂 </small>{next.date_raw}：{next.event}</span>}
        {p && p.n_overdue > 0 && <span className="pill a">催化剂待核查 {p.n_overdue}</span>}
      </div>
    </div>
  );
}
