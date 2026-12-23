// 名单右侧的个股预览：选中一行就能看到估值、走势和 PB 分位，不用进个股页再返回。
// 数字全部来自个股页同一组接口，这里不另算。
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { useStock, useValuation, type Row } from "../api/fin";
import { useKbCompany } from "../api/kb";
import { useQuote } from "../api/mkt";
import { Chart } from "../board/Chart";
import { fmt, type Col, type Fmt } from "../lib/fin";
import { overlayOf } from "../lib/overlay";
import { sourceName } from "../lib/provenance";
import { LIST_LIMIT, peekCode, usePeek } from "../store/peek";
import { useUi } from "../store/ui";
import { priceOption } from "./Quote";
import { PctBlock } from "./Valuation";

const FLAGS: [string, string][] = [["命中_PB", "PB"], ["命中_净现金", "净现金"], ["命中_预测股息率", "股息率"], ["命中_预测PE", "预测PE"]];

/** 低估名单：四个命中列并成一列圆点，导出的 CSV 仍是四列。 */
export function lowCols(cols: Col[]): Col[] {
  return cols
    .filter((c) => !FLAGS.some(([k]) => k === c.key))
    .map((c) => (c.key === "低估命中数" ? { ...c, label: "命中", tip: "圆点依次是 PB、净现金、预测股息率、预测PE；按命中数排序" } : c));
}

export function HitDots({ r }: { r: Row }) {
  const hit = FLAGS.filter(([k]) => r[k] === 1).map(([, l]) => l);
  return (
    <span title={hit.length ? `命中：${hit.join("、")}` : "没有命中"}>
      <span className="dots">{FLAGS.map(([k]) => <i key={k} className={r[k] === 1 ? "y" : ""} />)}</span>
      <small>{fmt(r.低估命中数, "int")}</small>
    </span>
  );
}

export function WithPeek({ rows, children }: { rows: Row[]; children: ReactNode }) {
  const on = useUi((s) => s.peek);
  const toggle = useUi((s) => s.togglePeek);
  const selected = usePeek((s) => s.code);
  const codes = useMemo(() => rows.slice(0, LIST_LIMIT).map((r) => String(r.code)), [rows]);
  const code = peekCode(codes, selected);
  if (!on) {
    return (
      <div className="withpeek off">
        <div className="main">{children}<button className="linkbtn" style={{ alignSelf: "flex-end", fontSize: 12 }} onClick={toggle}>显示个股预览</button></div>
      </div>
    );
  }
  return (
    <div className="withpeek">
      <div className="main">{children}</div>
      <aside className="aside stick peek" aria-label="个股预览">{code ? <Peek code={code} onClose={toggle} /> : <div className="card muted">名单是空的</div>}</aside>
    </div>
  );
}

/** 按住 ↑↓ 连续换股时，停下来才取数。 */
function useSettled(code: string): string {
  const [v, setV] = useState(code);
  useEffect(() => {
    const t = window.setTimeout(() => setV(code), 150);
    return () => window.clearTimeout(t);
  }, [code]);
  return v;
}

function Item({ v, label, f, cls }: { v: number | null | undefined; label: string; f: Fmt; cls?: string }) {
  return <div className="kpi"><b className={cls}>{fmt(v ?? null, f)}</b><span>{label}</span></div>;
}

function Peek({ code: raw, onClose }: { code: string; onClose: () => void }) {
  const code = useSettled(raw);
  const nav = useNavigate();
  const stock = useStock(code);
  const quote = useQuote(code);
  const kb = useKbCompany(code);
  const d = stock.data, q = quote.data;
  const val = useValuation(d?.security.a_code || code);
  const overlay = useMemo(() => overlayOf(kb.data, code), [kb.data, code]);
  const option = useMemo(() => (q && q.bars.length > 1 ? priceOption(q, overlay) : null), [q, overlay]);
  const lv = d?.live, m = d?.main;
  const pick = (k: "market_cap" | "PB" | "动态PE" | "预测股息率") => (lv && lv[k] != null ? lv[k] : (m?.[k] as number | null | undefined));
  const last = q?.last;
  const basis = lv && !lv.fallback ? `估值按 ${lv.date} 收盘` : `估值按 ${d?.meta.数据日期?.行情快照日 ?? "日期未知"} 快照`;
  const v = val.data;
  return (
    <>
      <div className="card">
        <div className="ch">
          <h2>{d?.security.name || code}</h2>
          <small className="muted" style={{ marginRight: "auto" }}>{code}{d?.security.sw_l1 ? ` ${d.security.sw_l1}` : ""}</small>
          <button onClick={() => nav(`/stock/${encodeURIComponent(code)}`)}>打开个股页</button>
          <button className="ghost" onClick={onClose} title="收起预览" aria-label="收起预览">✕</button>
        </div>
        {stock.error ? <small className="muted">{(stock.error as Error).message}</small> : !d ? <small className="muted">读取中…</small> : (
          <>
            <div className="kpis">
              <Item v={last?.close} label="收盘价" f="x" />
              <Item v={last?.change} label="涨跌幅" f="spct" cls={last?.change == null ? "" : last.change >= 0 ? "up" : "dn"} />
              <Item v={pick("market_cap")} label="总市值(亿)" f="yi" />
              <Item v={pick("PB")} label="PB" f="x" />
              <Item v={pick("动态PE")} label="动态PE" f="x1" />
              <Item v={pick("预测股息率")} label="预测股息率" f="pct" />
              <Item v={m?.["L/E3"] as number | null | undefined} label="L/E3" f="x" />
              <Item v={m?.兑现率_中位数 as number | null | undefined} label="兑现率中位" f="pct" />
            </div>
            <small className="muted">{last ? `收盘 ${last.date} ${sourceName(last.source)}，` : "没有每日行情，"}{basis}</small>
          </>
        )}
      </div>
      <div className="card">
        <div className="ch"><h3>走势</h3><small>近 1 年，不复权</small></div>
        {option ? <Chart option={option} height={190} /> : <small className="muted">{quote.isLoading ? "读取中…" : "还没有这只股票的日线。打开个股页点“临时拉取”，或加入自选后每天自动取。"}</small>}
      </div>
      <div className="card">
        <h3>PB 历史分位</h3>
        {v?.ok ? <PctBlock w={v.windows["5y"]} title="近 5 年" /> : <small className="muted">{val.isLoading ? "读取中…" : v && !v.ok ? v.reason : "财务数据库暂不可用"}</small>}
      </div>
    </>
  );
}
