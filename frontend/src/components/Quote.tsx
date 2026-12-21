// 个股页“行情与当日估值”（技术设计 6.5、6.7）：最新收盘与涨跌、近一年收盘走势、PE-TTM / PB-MRQ（主源或换源打标）、
// 汇率与日期；港股另给 EPS 换算成港元后的 PE 和 A/H 溢价，换算过程原样显示。数字全由后端算好。
import { useMemo } from "react";
import { ApiError } from "../api/client";
import { usePull, useQuote, type QuotePayload } from "../api/mkt";
import { useTasks } from "../api/hooks";
import { Chart } from "../board/Chart";
import { fmt as fmt0, type Fmt } from "../lib/fin";

const fmt = (v: number | null | undefined, f: Fmt) => fmt0(v ?? null, f);

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
}

const ccyText = (c: string | null | undefined) => (c === "HKD" ? "港元" : c === "USD" ? "美元" : "元");

export function QuoteCard({ code }: { code: string }) {
  const q = useQuote(code);
  const pull = usePull();
  const tasks = useTasks();
  const running = tasks.data?.runs.some((r) => r.task === "mkt.fetch" && (r.status === "queued" || r.status === "running"));
  const d = q.data;
  const option = useMemo(() => (d && d.bars.length > 1 ? priceOption(d) : null), [d]);
  const pullBtn = (
    <button disabled={running || pull.isPending} onClick={() => pull.mutate(code)} title="只取这一只的日线和当日估值，不改自选池">
      {running ? "取数中…" : "临时拉取"}
    </button>
  );
  if (q.error) {
    return <div className="card"><h3>行情与当日估值</h3><div className="banner err"><span>{(q.error as ApiError).message}</span></div></div>;
  }
  if (!d) return <div className="card"><h3>行情与当日估值</h3><small className="muted">读取中…</small></div>;
  const v = d.valuation, last = d.last;
  const hkd = d.fx?.["HKD/CNY"];
  return (
    <div className="card">
      <div className="ch">
        <h3>行情与当日估值</h3>
        <span className="row" style={{ gap: 8 }}>
          {last && <small>收盘 {last.date} · {last.source}</small>}
          {pullBtn}
        </span>
      </div>
      {pull.error && <div className="banner err"><span>{(pull.error as Error).message}</span></div>}
      {!last ? (
        <div className="banner info">
          <span>
            还没有这只股票的行情。{d.fetched.in_universe ? "它在每日取数范围里，等下一次取数。" : "它不在自选池和覆盖池里：点“临时拉取”取一次，或在数据中心把它加进自选。"}
            {d.fetched.failed ? ` 上次取数失败：${d.fetched.failed}` : ""}
          </span>
        </div>
      ) : (
        <>
          <div className="kpis">
            <div className="kpi">
              <b>{fmt(last.close, "x")}</b>
              <span>收盘价（{ccyText(d.currency)}，不复权）</span>
            </div>
            <div className="kpi">
              <b className={last.change == null ? "" : last.change >= 0 ? "up" : "dn"}>{last.change == null ? "-" : `${last.change >= 0 ? "+" : ""}${(last.change * 100).toFixed(2)}%`}</b>
              <span>涨跌幅（较前一交易日）</span>
            </div>
            <div className="kpi"><b>{fmt(v?.pe_ttm, "x1")}</b><span>PE-TTM{v && !v.primary ? "（换源）" : ""}</span></div>
            <div className="kpi"><b>{fmt(v?.pb_mrq, "x")}</b><span>PB-MRQ{v && !v.primary ? "（换源）" : ""}</span></div>
            <div className="kpi"><b>{fmt(v?.mcap, "yi")}</b><span>总市值（亿{ccyText(v?.currency)}）</span></div>
          </div>
          {option && <Chart option={option} height={180} />}
          {v?.note && <div className="banner warn"><span>{v.note}</span></div>}
          <small className="muted">
            日线来源：{last.source}（东方财富 → 腾讯 → 新浪自动换源）；估值 {v ? `${v.date} · ${v.source}` : "暂缺"}，PE、PB 锁定东方财富为主源。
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

function priceOption(d: QuotePayload) {
  const soft = css("--soft"), line = css("--line");
  return {
    grid: { left: 48, right: 12, top: 10, bottom: 24 },
    tooltip: { trigger: "axis" },
    xAxis: { type: "category", data: d.bars.map((b) => b[0]), axisLabel: { color: soft } },
    yAxis: { type: "value", scale: true, axisLabel: { color: soft }, splitLine: { lineStyle: { color: line, type: "dashed" } } },
    series: [{ type: "line", name: "收盘", data: d.bars.map((b) => b[4]), showSymbol: false, lineStyle: { color: css("--c1"), width: 1.4 } }],
  };
}
