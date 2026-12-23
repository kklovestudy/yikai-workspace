// 个股页“行情与当日估值”（技术设计 6.5、6.7）：最新收盘与涨跌、近一年收盘走势、PE-TTM / PB-MRQ（主源或换源打标）、
// 汇率与日期；港股另给 EPS 换算成港元后的 PE 和 A/H 溢价，换算过程原样显示。数字全由后端算好。
/* eslint-disable @typescript-eslint/no-explicit-any */
import { useMemo, useState } from "react";
import { ApiError } from "../api/client";
import { usePull, useQuote, useWatch, type QuotePayload } from "../api/mkt";
import { useTasks } from "../api/hooks";
import { GroupSelect } from "./Watch";
import { Chart } from "../board/Chart";
import { fmt as fmt0, type Fmt } from "../lib/fin";
import { sourceName } from "../lib/provenance";

const fmt = (v: number | null | undefined, f: Fmt) => fmt0(v ?? null, f);

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
}

const ccyText = (c: string | null | undefined) => (c === "HKD" ? "港元" : c === "USD" ? "美元" : "元");

/** 叠在走势图上的研究锚点：目标价水平线、评级日竖线、边际变化打点（按影响方向着色）。 */
export interface PriceOverlay {
  target: { mid: number | null; low: number | null; high: number | null; currency: string; raw: string; blocked: string } | null;
  rating: string;
  ratingDate: string;
  changes: { date: string; direction: string; title: string }[];
}

export function QuoteCard({ code, overlay }: { code: string; overlay?: PriceOverlay }) {
  const [years, setYears] = useState(1);
  const q = useQuote(code, years);
  const pull = usePull();
  const watch = useWatch();
  const tasks = useTasks();
  const running = tasks.data?.runs.some((r) => r.task === "mkt.fetch" && (r.status === "queued" || r.status === "running"));
  const d = q.data;
  const option = useMemo(() => (d && d.bars.length > 1 ? priceOption(d, overlay) : null), [d, overlay]);
  const tgtSkip = overlay?.target?.mid != null && d && overlay.target.currency && overlay.target.currency !== d.currency;
  const exAfter = overlay?.target?.blocked;
  const pullBtn = (
    <button disabled={running || pull.isPending} onClick={() => pull.mutate(code)} title="只取这一只的日线和当日估值，不改自选池">
      {running ? "取数中…" : "临时拉取"}
    </button>
  );
  if (q.error) {
    return <div className="card"><h3>行情与当日估值</h3><div className="banner err"><span>{(q.error as ApiError).message}</span></div></div>;
  }
  if (!d) return <div className="card"><h3>行情与当日估值</h3><small className="muted">读取中…</small></div>;
  const v = d.valuation && { ...d.valuation, source: sourceName(d.valuation.source) };
  const last = d.last && { ...d.last, source: sourceName(d.last.source) };
  const hkd = d.fx?.["HKD/CNY"];
  const valDay = v && <small className="muted">{v.date} · {v.source}</small>;
  return (
    <div className="card">
      <div className="ch">
        <h3>行情与当日估值</h3>
        <span className="row" style={{ gap: 8 }}>
          {last && <small>收盘 {last.date} · {last.source}</small>}
          {d.watched && <GroupSelect code={code} group={d.watch_group ?? ""} />}
          <button disabled={watch.isPending} onClick={() => watch.mutate({ code, on: !d.watched })} title="自选池里的股票每天收盘后自动取数">{d.watched ? "移出自选" : "加入自选"}</button>
          {pullBtn}
        </span>
      </div>
      {watch.error && <div className="banner err"><span>{(watch.error as Error).message}</span></div>}
      {pull.error && <div className="banner err"><span>{(pull.error as Error).message}</span></div>}
      {!last ? (
        <div className="banner info">
          <span>
            还没有这只股票的行情。{d.fetched.in_universe ? "它在每日取数范围里，等下一次取数。" : "它不在自选池和覆盖池里：点“临时拉取”取一次，或点“加入自选”以后每天自动取。"}
            {d.fetched.failed ? ` 上次取数失败：${d.fetched.failed}` : ""}
          </span>
        </div>
      ) : (
        <>
          <div className="kpis">
            <div className="kpi">
              <b>{fmt(last.close, "x")}</b>
              <span>收盘价（{ccyText(d.currency)}，不复权）</span>
              <small className="muted">{last.date} · {last.source}</small>
            </div>
            <div className="kpi">
              <b className={last.change == null ? "" : last.change >= 0 ? "up" : "dn"}>{last.change == null ? "-" : `${last.change >= 0 ? "+" : ""}${(last.change * 100).toFixed(2)}%`}</b>
              <span>涨跌幅（较前一交易日）</span>
              <small className="muted">{last.date} · {last.source}</small>
            </div>
            <div className="kpi"><b>{fmt(v?.pe_ttm, "x1")}</b><span>PE-TTM{v && !v.primary ? "（换源）" : ""}</span>{valDay}</div>
            <div className="kpi"><b>{fmt(v?.pb_mrq, "x")}</b><span>PB-MRQ{v && !v.primary ? "（换源）" : ""}</span>{valDay}</div>
            <div className="kpi"><b>{fmt(v?.mcap, "yi")}</b><span>总市值（亿{ccyText(v?.currency)}）</span>{valDay}</div>
          </div>
          {option && (
            <>
              <div className="row" style={{ gap: 8, alignItems: "center" }}>
                <div className="seg">
                  {[1, 3].map((y) => <button key={y} className={years === y ? "on" : ""} onClick={() => setYears(y)}>近 {y} 年</button>)}
                </div>
                {overlay && (
                  <small className="muted">
                    {overlay.target?.mid != null && !tgtSkip && !exAfter ? `虚线：目标价 ${overlay.target.raw}` : ""}
                    {overlay.ratingDate ? ` · 竖线：评级日 ${overlay.ratingDate}` : ""}
                    {overlay.changes.length ? ` · 圆点：边际变化（蓝正面 / 橙负面）` : ""}
                    {tgtSkip ? ` · 目标价是 ${overlay.target!.currency}，与本页股价币种不同，不画` : ""}
                    {!tgtSkip && exAfter ? ` · 目标价没有画：${exAfter}` : ""}
                  </small>
                )}
              </div>
              <Chart option={option} height={overlay ? 300 : 240} />
            </>
          )}
          {v?.note && <div className="banner warn"><span>{v.note}</span></div>}
          <small className="muted">
            日线来源：{last.source}（东方财富 → 腾讯 → 新浪自动换源），不复权：分红除权日会有缺口，目标价已按送转、拆股、配股折算到最新口径，现金分红不扣；估值 {v ? `${v.date} · ${v.source}` : "暂缺"}，PE、PB 锁定东方财富为主源。
            {hkd ? ` 汇率 HKD/CNY ${hkd.rate.toFixed(4)}（${hkd.kind}，${hkd.date}）。` : ""}
            {d.fetched.failed ? ` 最近一次取数失败、显示的是上次数据：${d.fetched.failed}` : ""}
          </small>
        </>
      )}
      {d.hk && <HkConversion h={d.hk} />}
    </div>
  );
}

function HkConversion({ h }: { h: NonNullable<QuotePayload["hk"]> }) {
  const unit = h.price_ccy === "CNY" ? "元" : "港元";
  const hasEps = h.eps_cny != null;
  return (
    <div style={{ borderTop: "1px solid var(--line)", paddingTop: 10, display: "flex", flexDirection: "column", gap: 6 }}>
      <b>港股估值换算（{h.price_ccy === "CNY" ? "人民币柜台，不换汇率" : "EPS 先换成港元"}）</b>
      {(hasEps || h.ah) && (
        <dl className="kv2">
          {hasEps && (
            <>
              <dt>EPS（{h.e1_year}E）</dt>
              <dd>{fmt(h.eps_cny, "x")} 元{h.price_ccy !== "CNY" && <> → {fmt(h.eps_hkd, "x")} 港元</>}</dd>
              <dt>PE（{h.e1_year}E，{unit}口径）</dt>
              <dd><b>{h.ok ? fmt(h.pe_e1, "x1") : "-"}</b></dd>
            </>
          )}
          {h.ah && (
            <>
              <dt>A/H 溢价</dt>
              <dd className={h.ah.premium >= 0 ? "up" : "dn"}>{(h.ah.premium * 100).toFixed(1)}%</dd>
            </>
          )}
        </dl>
      )}
      {h.reason && <small className="muted">{h.reason}</small>}
      {(h.warnings ?? []).map((w) => <small key={w} className="dn">{w}</small>)}
      {h.process && <small className="muted">{h.process}</small>}
      {h.ah && <small className="muted">{h.ah.process}（A 股 {h.ah.a_date}、H 股 {h.ah.h_date} 收盘）</small>}
    </div>
  );
}

export function priceOption(d: QuotePayload, ov?: PriceOverlay) {
  const soft = css("--soft"), line = css("--line");
  const dates = d.bars.map((b) => b[0]);
  const closes = d.bars.map((b) => b[4]);
  const at = (day: string) => dates.find((x) => x >= day);
  const tgt = ov?.target && ov.target.mid != null && (!ov.target.currency || ov.target.currency === d.currency) && !ov.target.blocked ? ov.target : null;
  const marks: any[] = [];
  for (const e of d.ex_rights ?? []) {
    marks.push({ xAxis: e.date, lineStyle: { color: css("--amber"), type: "dotted", width: 1 }, label: { formatter: "除权?", color: css("--amber"), position: "end", fontSize: 11 } });
  }
  for (const e of d.corp_actions ?? []) {
    marks.push({ xAxis: at(e.date) ?? e.date, lineStyle: { color: soft, type: "dotted", width: 1 }, label: { formatter: `除权 ÷${+e.factor.toFixed(2)}`, color: soft, position: "end", fontSize: 11 } });
  }
  const ys = [...closes];
  if (tgt) {
    marks.push({ yAxis: tgt.mid, name: "目标价", lineStyle: { color: css("--blue"), type: "dashed", width: 1.4 }, label: { formatter: `目标价 ${tgt.raw}`, color: css("--blue"), position: "insideEndTop" } });
    ys.push(tgt.mid!);
    for (const v of [tgt.low, tgt.high]) {
      if (v != null && v !== tgt.mid) {
        marks.push({ yAxis: v, lineStyle: { color: css("--blue"), type: "dotted", width: 1, opacity: 0.6 }, label: { show: false } });
        ys.push(v);
      }
    }
  }
  const rd = ov?.ratingDate ? at(ov.ratingDate) : undefined;
  if (rd) marks.push({ xAxis: rd, lineStyle: { color: soft, type: "solid", width: 1 }, label: { formatter: `评级 ${ov!.rating || ""}`, color: soft, position: "end", fontSize: 11 } });
  const color = (dir: string) => (dir === "正面" ? css("--blue") : dir === "负面" ? css("--amber") : soft);
  const pts = (ov?.changes ?? []).flatMap((c) => {
    const x = at(c.date);
    if (!x) return [];
    return [{ value: [x, closes[dates.indexOf(x)]], name: c.title, date: c.date, dir: c.direction, itemStyle: { color: color(c.direction) } }];
  });
  const lo = Math.min(...ys), hi = Math.max(...ys), pad = (hi - lo) * 0.06 || hi * 0.05;
  return {
    grid: { left: 48, right: 12, top: rd || d.ex_rights?.length || d.corp_actions?.length ? 26 : 16, bottom: 24 },
    tooltip: {
      trigger: "axis",
      formatter: (ps: any[]) => {
        const p = ps.find((x) => x.seriesName === "收盘");
        const e = ps.filter((x) => x.seriesName === "边际变化");
        return [`${p?.axisValue ?? ""} 收盘 ${p?.data ?? "-"}`, ...e.map((x) => `${x.data.dir || "影响未填"}：${x.data.name || ""}（${x.data.date}）`)].join("<br>");
      },
    },
    xAxis: { type: "category", data: dates, axisLabel: { color: soft } },
    yAxis: { type: "value", min: +(lo - pad).toFixed(2), max: +(hi + pad).toFixed(2), axisLabel: { color: soft, showMinLabel: false, showMaxLabel: false }, splitLine: { lineStyle: { color: line, type: "dashed" } } },
    series: [
      { type: "line", name: "收盘", data: closes, showSymbol: false, lineStyle: { color: css("--c1"), width: 1.4 },
        markLine: marks.length ? { silent: true, symbol: "none", data: marks } : undefined },
      ...(pts.length ? [{ type: "scatter", name: "边际变化", data: pts, symbolSize: 9, z: 5 }] : []),
    ],
  };
}
