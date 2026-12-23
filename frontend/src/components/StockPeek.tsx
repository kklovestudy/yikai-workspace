// 名单右侧的个股预览：选中一行就能看到估值、走势和 PB 分位，不用进个股页再返回。
// 数字全部来自个股页同一组接口，这里不另算。
import { Fragment, useEffect, useMemo, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { useStock, useValuation, type Row } from "../api/fin";
import { useKbCompany } from "../api/kb";
import { useQuote } from "../api/mkt";
import { Chart } from "../board/Chart";
import { useChartTheme } from "../lib/chartStyle";
import { fmt, type Col } from "../lib/fin";
import { ratingClass, targetText, upsideText } from "../lib/kb";
import { nextCatalyst, overlayOf, primaryProfile } from "../lib/overlay";
import { sourceName } from "../lib/provenance";
import { useSettled } from "../lib/useSettled";
import { LIST_LIMIT, peekCode, usePeek } from "../store/peek";
import { useUi } from "../store/ui";
import { Item, liveOr } from "./QuickFacts";
import { priceOption } from "./Quote";
import { PctBlock } from "./Valuation";
import { WatchButton } from "./Watch";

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
      <aside className="aside stick peek" aria-label="个股预览">{code ? <Peek code={code} onClose={toggle} rows={rows} /> : <div className="card muted">名单是空的</div>}</aside>
    </div>
  );
}

/** 从首页、评级表点一行弹出的快览，内容和名单旁的预览相同。 */
export function Drawer({ code }: { code: string }) {
  const close = () => usePeek.getState().setDrawer(null);
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);
  return <aside className="drawer fin peek" aria-label="个股快览"><Peek code={code} onClose={close} /></aside>;
}

/** rows：所在的名单，用来带出名单自己算的数（PB-ROE 的合理 PB）。 */
function Peek({ code: raw, onClose, rows }: { code: string; onClose: () => void; rows?: Row[] }) {
  const code = useSettled(raw);
  // 要按停下来的那一只找行：按刚选中的找，会把下一家的数摆在这一家名下
  const row = rows?.find((r) => String(r.code) === code);
  const nav = useNavigate();
  const stock = useStock(code);
  const quote = useQuote(code);
  const kb = useKbCompany(code);
  const d = stock.data, q = quote.data;
  const val = useValuation(d?.security.a_code || code);
  const overlay = useMemo(() => overlayOf(kb.data, code), [kb.data, code]);
  const theme = useChartTheme();
  const option = useMemo(() => {
    void theme; // 颜色从页面取，配色变了要重算
    return q && q.bars.length > 1 ? priceOption(q, overlay) : null;
  }, [q, overlay, theme]);
  const lv = d?.live, m = d?.main;
  const p = primaryProfile(kb.data, code);
  const next = nextCatalyst(p);
  const fair = row?.合理PB as number | null | undefined;
  const last = q?.last;
  const basis = lv && !lv.fallback ? `估值按 ${lv.date} 收盘` : `估值按 ${d?.meta.数据日期?.行情快照日 ?? "日期未知"} 快照`;
  const v = val.data;
  return (
    <Fragment key={code}>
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
              <Item v={liveOr(d, "market_cap")} label="总市值(亿)" f="yi" />
              <Item v={liveOr(d, "PB")} label="PB" f="x" />
              <Item v={liveOr(d, "动态PE")} label="动态PE" f="x1" />
              <Item v={liveOr(d, "预测股息率")} label="预测股息率" f="pct" />
              <Item v={m?.["L/E3"] as number | null | undefined} label="L/E3" f="x" />
              <Item v={m?.兑现率_中位数 as number | null | undefined} label="兑现率中位" f="pct" />
            </div>
            <small className="muted">{last ? `收盘 ${last.date} ${sourceName(last.source)}，` : "没有每日行情，"}{basis}</small>
            {fair != null && <small>合理 PB <b>{fmt(fair, "x")}</b>，是现价 PB 的 <b>{fmt((row?.合理比实际 ?? null) as number | null, "x")}</b> 倍</small>}
            {p && (
              <small>
                <span className={`pill ${ratingClass(p.rating)}`}>{p.rating || p.rating_raw || "未评级"}</span>{" "}
                目标价 {p.target_raw ? `${targetText(p)} ${p.currency}` : "-"}，距目标价 <b title={p.upside_note}>{upsideText(p.upside, p.upside_note)}</b>
              </small>
            )}
            {next && <small>下一个催化剂：{next.date_raw} {next.event}</small>}
            {q && (
              <div className="row">
                <WatchButton code={code} watched={q.watched} onText="移出自选" offText="加入自选" />
              </div>
            )}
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
    </Fragment>
  );
}
