// 行情与汇率：/api/mkt/*、/api/stocks/{code}/quote。数据集 mkt.* 变化时随 STOCK_KEY / MKT_KEY 失效重取。
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import { STOCK_KEY } from "./fin";
import { TASKS_KEY } from "./hooks";
import type { Res, RunInfo } from "./types";

export const MKT_KEY = ["mkt"] as const;

export interface FxInfo {
  pair: string;
  rate: number;
  date: string;
  kind: "中间价" | "即期";
  source: string;
}

export interface QuoteValuation {
  date: string;
  price: number | null;
  pe_ttm: number | null;
  pb_mrq: number | null;
  mcap: number | null;
  currency: string;
  source: string;
  primary: boolean;
  intraday: boolean;
  fetched_at: string;
  note: string;
}

export interface HkBlock {
  ok: boolean;
  reason?: string;
  /** 股价币种：8xxxx.HK 人民币柜台为 CNY */
  price_ccy?: string;
  /** 算出来了但需要留意的地方（两地日期不一致等） */
  warnings?: string[];
  a_code?: string;
  e1?: number;
  e1_year?: number | string;
  shares?: number;
  eps_cny?: number;
  eps_hkd?: number | null;
  pe_e1?: number | null;
  process?: string;
  fx?: FxInfo | null;
  ah?: { a_price: number; a_date: string; h_date?: string; h_price_cny: number; premium: number; process: string };
}

export interface QuotePayload {
  code: string;
  currency: string;
  /** [date, open, high, low, close, volume, source] */
  bars: [string, number | null, number | null, number | null, number, number | null, string][];
  last: { date: string; close: number; prev_close: number | null; change: number | null; source: string } | null;
  valuation: QuoteValuation | null;
  fx: Record<string, FxInfo> | null;
  hk: HkBlock | null;
  /** 已查明、改变股数的除权（送转、配股） */
  corp_actions?: { date: string; text: string; factor: number }[];
  /** 不复权日线里单日跌幅超过涨跌停、除权数据又解释不了的日子（疑似送转、拆股除权） */
  ex_rights?: { date: string; prev_date: string; change: number }[];
  fetched: { version: string | null; created_at: string | null; failed: string | null; in_universe: boolean };
}

export type MktSettings = Res<"MktConfig">;

export interface MktStatusRow {
  code: string;
  pools: string[];
  date: string | null;
  close: number | null;
  source: string | null;
  pe_ttm: number | null;
  pb_mrq: number | null;
  val_primary: boolean | null;
  val_date: string | null;
}

export interface MktDatasetState {
  version: string;
  created_at: string;
  data_date: string | null;
  rows: number | null;
  summary: string;
  failed: Record<string, string> | string[] | null;
  /** 日线中间缺、还没补上的区间 */
  gaps?: Record<string, [string, string][]>;
  targets: Record<string, string> | null;
  note: string | null;
}

export interface MktStatus {
  rows: MktStatusRow[];
  datasets: Record<string, MktDatasetState | null>;
  fx: Record<string, FxInfo>;
  /** 最近一次行情源交叉核对；还没有核对过为 null */
  xcheck?: { date: string; level: "ok" | "warn" | "stop" | "none"; codes: number; text: string } | null;
  settings: MktSettings;
}

export function useQuote(code: string, years = 1) {
  return useQuery({
    queryKey: [...STOCK_KEY, code, "quote", years],
    queryFn: () => api.get<QuotePayload>(`/api/stocks/${encodeURIComponent(code)}/quote${years > 1 ? `?years=${years}` : ""}`),
    enabled: !!code,
    retry: false,
    staleTime: 60_000,
  });
}

export function useMktStatus(enabled = true) {
  return useQuery({
    queryKey: [...STOCK_KEY, "mkt-status"],
    queryFn: () => api.get<MktStatus>("/api/mkt/status"),
    enabled,
    retry: false,
    staleTime: 30_000,
  });
}

export function useSaveMktSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (s: MktSettings) => api.put<MktSettings>("/api/mkt/settings", s),
    onSettled: () => void qc.invalidateQueries({ queryKey: STOCK_KEY }),
  });
}

export function usePull() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (code: string) => api.post<RunInfo>(`/api/stocks/${encodeURIComponent(code)}/pull`),
    onSettled: () => void qc.invalidateQueries({ queryKey: TASKS_KEY }),
  });
}
