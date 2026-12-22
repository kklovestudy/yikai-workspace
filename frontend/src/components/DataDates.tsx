// 个股页“数据日期”条：本页每类数字的日期和来源，日期对不上时单独提示。
import type { StockPayload } from "../api/fin";
import type { RatingRow } from "../api/kb";
import { useQuote } from "../api/mkt";
import { dateGaps, priceDay, stockSources } from "../lib/provenance";

export function DataDates({ code, d, profile }: { code: string; d?: StockPayload; profile?: RatingRow }) {
  const q = useQuote(code);
  const xs = stockSources(d, q.data, profile);
  const gaps = dateGaps(d, q.data, profile);
  if (!xs.length) return null;
  return (
    <div className="card" style={{ gap: 6 }}>
      <div className="datadates">
        <b>数据日期</b>
        {xs.map((x) => (
          <span key={x.item}>
            <small>{x.item}</small> {x.date ?? "日期未知"}
            <small> {x.source}{x.lag != null && x.lag > 0 ? `，早 ${x.lag} 天` : ""}</small>
          </span>
        ))}
      </div>
      {gaps.length > 0 && <small style={{ color: "var(--amber)" }}>日期不一致：{gaps.join("；")}。放在一起比较时请留意。</small>}
    </div>
  );
}

/** 榜单里现价下面的日期；比全表最新的旧时用提醒色。 */
export function PriceDay({ date, latest }: { date?: string | null; latest?: string | null }) {
  const t = priceDay(date, latest);
  return t && <small style={t.old ? { color: "var(--amber)" } : undefined}>{t.text}</small>;
}
