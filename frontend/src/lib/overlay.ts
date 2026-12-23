// 走势图上叠加的研究锚点：从研究档案里取目标价、评级日和边际变化。个股页和名单旁的预览共用。
import type { CompanyPayload } from "../api/kb";
import type { PriceOverlay } from "../components/Quote";
import { targetText } from "./kb";

/** 研究锚点：评级挂在本页代码上的那份优先，其次第一份。 */
export function primaryProfile(kb: CompanyPayload | undefined, code: string) {
  const ps = kb?.profiles ?? [];
  return ps.find((p) => p.code === code) ?? ps[0];
}

export function overlayOf(kb: CompanyPayload | undefined, code: string): PriceOverlay | undefined {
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

/** 最近一个还没到期的催化剂；日期看不出来的不算。 */
export function nextCatalyst(p: ReturnType<typeof primaryProfile>, today = new Date().toISOString().slice(0, 10)) {
  return (p?.catalysts ?? [])
    .filter((c) => !c.overdue && (c.due || c.start) && (c.due || c.start) >= today)
    .sort((a, b) => (a.start || a.due).localeCompare(b.start || b.due))[0];
}
