// 财务筛选各名单页签共用：筛选条件的保存、覆盖/评级列。
import type { Row } from "../api/fin";
import type { CoverageBrief } from "../api/kb";
import type { Col } from "../lib/fin";
import { dirClass, ratingClass } from "../lib/kb";
import { useListCtx } from "../store/listctx";
import type { SortState } from "./FinTable";

export interface ViewState {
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
export const DEF: ViewState = { q: "", ind: "", mcap: 0, sort: { key: null, dir: 0 }, chips: false, dom: "", extra: "", extra2: "", cov: "" };
export const COV_COL: Col = { key: "_cov", label: "覆盖/评级", fmt: "text", tip: "研究知识库里的覆盖档位和评级；悬停看目标价和最近一条边际变化" };

/** 把研究知识库的覆盖摘要并进名单行：_cov 用于排序和导出（如“L1 Buy”），_covInfo 用于显示。 */
export function withCoverage(rows: Row[], cov: Record<string, CoverageBrief> | undefined): Row[] {
  if (!cov) return rows;
  return rows.map((r) => {
    const c = cov[String(r.code ?? "")] ?? (r.hk_code ? cov[String(r.hk_code)] : undefined);
    if (!c) return { ...r, _cov: null };
    return { ...r, _cov: `${c.coverage_level || "L1"} ${c.rating || c.rating_raw || "未评级"}`.trim() };
  });
}

export function CovCell({ r, cov }: { r: Row; cov?: Record<string, CoverageBrief> }) {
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

export function useViewState(key: string): [ViewState, (p: Partial<ViewState>) => void] {
  const saved = useListCtx((s) => s.views[key]) as ViewState | undefined;
  const save = useListCtx((s) => s.saveView);
  const st = saved ?? DEF;
  return [st, (p) => save(key, { ...st, ...p })];
}
