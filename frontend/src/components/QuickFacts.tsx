// 一只股票的几个要点，给 Ctrl K 搜索右侧用。不带图：这部分随外壳加载，不能把图表库带进来。
import { useStock } from "../api/fin";
import { useKbCompany } from "../api/kb";
import { useQuote } from "../api/mkt";
import { fmt, type Fmt } from "../lib/fin";
import { ratingClass, upsideText } from "../lib/kb";
import { nextCatalyst, primaryProfile } from "../lib/overlay";
import { useSettled } from "../lib/useSettled";

export function Item({ v, label, f, cls }: { v: number | null | undefined; label: string; f: Fmt; cls?: string }) {
  return <div className="kpi"><b className={cls}>{fmt(v ?? null, f)}</b><span>{label}</span></div>;
}

/** 总市值这几项有收盘联动就用联动值，否则用快照；和个股页一致。 */
export function liveOr(d: ReturnType<typeof useStock>["data"], k: "market_cap" | "PB" | "动态PE" | "预测股息率") {
  return d?.live?.[k] ?? (d?.main?.[k] as number | null | undefined);
}

export function QuickFacts({ code: raw }: { code: string }) {
  const code = useSettled(raw);
  const stock = useStock(code), quote = useQuote(code), kb = useKbCompany(code);
  const d = stock.data, last = quote.data?.last;
  const p = primaryProfile(kb.data, code);
  const next = nextCatalyst(p);
  // 换股时接口先留着上一只的数据，代码对不上就当作还在读取
  const fresh = d && (d.security.code === code || d.security.hk_code === code || d.security.a_code === code);
  if (stock.error && !p && !last) return <small className="muted">{(stock.error as Error).message}</small>;
  if (!fresh && !stock.error) return <small className="muted">读取中…</small>;
  return (
    <div className="fin">
      <b>{d?.security.name || p?.company || code}</b> <small>{code}{d?.security.sw_l1 ? ` ${d.security.sw_l1}` : ""}</small>
      <div className="kpis">
        <Item v={last?.close} label="收盘价" f="x" />
        <Item v={last?.change} label="涨跌幅" f="spct" cls={last?.change == null ? "" : last.change >= 0 ? "up" : "dn"} />
        <Item v={liveOr(d, "PB")} label="PB" f="x" />
        <Item v={liveOr(d, "动态PE")} label="动态PE" f="x1" />
      </div>
      {last && <small>收盘 {last.date}</small>}
      {p && (
        <p className="note" style={{ margin: "6px 0 0" }}>
          <span className={`pill ${ratingClass(p.rating)}`}>{p.rating || p.rating_raw || "未评级"}</span> 距目标价 {upsideText(p.upside, p.upside_note)}
        </p>
      )}
      {next && <p className="note" style={{ margin: "6px 0 0" }}>下一个催化剂：{next.date_raw} {next.event}</p>}
    </div>
  );
}
