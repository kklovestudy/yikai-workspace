// 首页「核心跟踪」：自选里这个分组每只的最新收盘、涨跌和估值。数字和日期都由后端给出，这里只显示。
import { Link, useNavigate } from "react-router-dom";
import { useTrack, type TrackRow } from "../api/mkt";
import { fmt, signClass } from "../lib/fin";
import { priceText } from "../lib/kb";
import { useListCtx } from "../store/listctx";
import { usePeek } from "../store/peek";

const amber = { color: "var(--amber)" };

export function CoreTrack() {
  const q = useTrack(true);
  const nav = useNavigate();
  const setCtx = useListCtx((x) => x.setCtx);
  const rows = q.data?.rows ?? [];
  const open = (r: TrackRow) => {
    setCtx({ label: "首页 · 核心跟踪", path: "/", codes: rows.map((x) => x.code) });
    nav(`/stock/${encodeURIComponent(r.code)}`);
  };
  return (
    <div className="card fin">
      <div className="ch">
        <h3>核心跟踪{rows.length ? ` · ${rows.length} 只` : ""}</h3>
        <Link to="/data" style={{ fontSize: 13 }}>自选分组 →</Link>
      </div>
      {q.error ? <div className="banner err"><span>{(q.error as Error).message}</span></div>
        : !q.data ? <small className="muted">读取中…</small>
          : rows.length === 0 ? <small className="muted">还没有股票。在个股页或数据中心把自选的分组改成“核心跟踪”，这里每天显示它们的涨跌和估值。</small>
            : <TrackTable rows={rows} open={open} />}
    </div>
  );
}

function TrackTable({ rows, open }: { rows: TrackRow[]; open: (r: TrackRow) => void }) {
  return (
    <>
      <div className="tw" style={{ maxHeight: 360 }}>
        <table className="ft">
          <thead>
            <tr><th className="l nos">公司</th><th className="nos">收盘</th><th className="nos">涨跌</th><th className="nos">收盘日期</th><th className="nos">PE-TTM</th><th className="nos">PB-MRQ</th><th className="nos">估值日期</th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.code} className="go" title="点一下看快览" onClick={() => usePeek.getState().setDrawer(r.code)}>
                <td className="l"><a onClick={(e) => { e.stopPropagation(); open(r); }}>{r.name || r.code}</a><small>{r.code}</small></td>
                <td>{priceText(r.close, r.currency)}</td>
                <td className={signClass(r.change, "spct")} title={r.change_note || undefined}>
                  {fmt(r.change, "spct")}{r.change_note && <small style={amber}>{r.change_note.split(/[，：]/)[0]}</small>}
                </td>
                <td style={r.stale ? amber : undefined} title={r.stale ? "没有更新到最近一个交易日：停牌，或还没取到" : undefined}>{r.date ?? "未取到"}</td>
                <td>{fmt(r.pe_ttm, "x1")}</td>
                <td>{fmt(r.pb_mrq, "x")}</td>
                <td style={r.val_date && r.val_date !== r.date ? amber : undefined}>
                  {r.val_date ?? "-"}{r.val_primary === false && <small title="东方财富没取到，用了备用源">换源</small>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small className="muted">涨跌按不复权收盘算，除息日会包含分红的缺口。橙色日期表示不是最近一个交易日的，或和收盘不是同一天。</small>
    </>
  );
}
