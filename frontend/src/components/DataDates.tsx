// 个股页“数据日期”条：本页每类数字的日期和来源，平时收成一行；日期对不上的提示不用展开就能看到。
import type { StockPayload } from "../api/fin";
import type { Profile } from "../api/kb";
import { useQuote } from "../api/mkt";
import { dateGaps, priceDay, stockSources } from "../lib/provenance";

export function DataDates({ code, d, profile }: { code: string; d?: StockPayload; profile?: Profile }) {
  const q = useQuote(code);
  const xs = stockSources(d, q.data, profile);
  const gaps = dateGaps(d, q.data, profile);
  if (!xs.length) return null;
  return (
    <details className="card dates">
      <summary>
        <b>数据日期</b> {xs[0].item} {xs[0].date ?? "日期未知"}，共 {xs.length} 项
        {gaps.length > 0 && <span className="gap">日期不一致：{gaps.join("；")}。放在一起比较时请留意。</span>}
      </summary>
      <div className="datadates">
        {xs.map((x) => (
          <span key={x.item}>
            <small>{x.item}</small> {x.date ?? "日期未知"}
            <small> {x.source}{x.lag != null && x.lag > 0 ? `，早 ${x.lag} 天` : ""}</small>
          </span>
        ))}
      </div>
    </details>
  );
}

/** 榜单里现价下面的日期；比全表最新的旧时用提醒色。 */
export function PriceDay({ date, latest }: { date?: string | null; latest?: string | null }) {
  const t = priceDay(date, latest);
  return t && <small style={t.old ? { color: "var(--amber)" } : undefined}>{t.text}</small>;
}
