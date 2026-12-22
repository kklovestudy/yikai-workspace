// 首页每日驾驶舱：/api/home/brief；防旧财务库：/api/finance-db/guard。
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import { KB_KEY } from "./kb";

export const HOME_KEY = ["home"] as const;

export interface Freshness {
  key: string;
  label: string;
  level: "warn" | "info";
  link: string;
  status: "ok" | "stale" | "missing";
  latest: string | null;
  expected: string | null;
  note: string;
}

export interface CoverageRow {
  company: string;
  code: string | null;
  vault: string;
  industry: string;
  rating: string;
  rating_raw: string;
  target_raw: string;
  target_adj?: number | null;
  target_factor?: number;
  currency: string;
  price: number | null;
  price_currency: string | null;
  price_date: string | null;
  upside: number | null;
  upside_note: string;
  rating_date: string;
  latest_change_date: string;
  latest_change_direction: string;
  n_overdue: number;
  implied: string;
  deviation: string;
  near_target: boolean;
  price_source?: string | null;
}

export interface BriefCatalyst {
  vault: string;
  vault_dir: string;
  folder: string;
  company: string;
  code: string;
  event: string;
  date_raw: string;
  start: string;
  due: string;
  type: string;
  status: string;
  overdue: boolean;
  path: string;
}

export interface BriefChange {
  vault: string;
  vault_dir: string;
  folder: string;
  company: string;
  code: string;
  date: string;
  title: string;
  direction: string;
  direction_raw: string;
  path: string;
}

export interface DbGuard {
  status: "ok" | "older" | "unknown" | "none";
  message: string;
  current?: { latest_period: string | null; size: number; fingerprint: string; error: string | null };
  recorded?: { latest_period: string | null; size: number; host: string; seen_at: string } | null;
}

export interface Brief {
  today: string;
  freshness: Freshness[];
  coverage: { rows: CoverageRow[]; price_date: string | null; levels: string[]; buy_min: number; sell_max: number } | null;
  /** broad：日期宽泛（季度、半年、全年等跨度超过 days 天）且区间覆盖今天的，单独一栏 */
  catalysts: { upcoming: BriefCatalyst[]; broad?: BriefCatalyst[]; overdue: BriefCatalyst[]; days: number } | null;
  changes: { rows: BriefChange[]; days: number; since: string } | null;
  kb_reason: string | null;
  finance_db: DbGuard;
}

export function useBrief() {
  return useQuery({
    queryKey: [...HOME_KEY, "brief"],
    queryFn: () => api.get<Brief>("/api/home/brief"),
    retry: false,
    staleTime: 60_000,
    refetchOnWindowFocus: true,
  });
}

export function useDbGuard() {
  return useQuery({ queryKey: [...HOME_KEY, "dbguard"], queryFn: () => api.get<DbGuard>("/api/finance-db/guard"), retry: false, staleTime: 60_000 });
}

export function useAcceptDb() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<DbGuard>("/api/finance-db/guard/accept"),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: HOME_KEY });
      void qc.invalidateQueries({ queryKey: KB_KEY });
    },
  });
}
