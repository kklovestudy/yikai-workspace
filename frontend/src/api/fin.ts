// 财务筛选、个股一页通、全局搜索接口：/api/fin/*、/api/stocks/*、/api/search。
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "./client";

export const FIN_KEY = ["fin"] as const;
export const STOCK_KEY = ["stock"] as const;

export type FinView = "low" | "real" | "narrative" | "quarterly" | "pbroe" | "chip";
export type Cell = string | number | null;
export type Row = Record<string, Cell>;

export interface Frame {
  columns: string[];
  rows: Cell[][];
}

export interface ViewPayload extends Frame {
  view: FinView;
  years?: number[];
  latest?: string | null;
  funnel?: Frame;
}

export interface FinMeta {
  meta: {
    generated_at: string;
    host?: string;
    数据日期: { 行情快照日?: string; 一致预期日期?: string; 财务最新报告期?: string; 财务最新报告期覆盖家数?: number };
    基准年: number;
    "E1~E3年份": number[];
    "PB-ROE"?: { 最近建档调仓日?: string; 最近调仓日?: string; 本期变动?: string; 相对上期?: string; 参数?: Record<string, unknown> };
    筹码?: { 截至?: string; 参数?: Record<string, number> } | null;
    参数: Record<string, string | number>;
  };
  version: string | null;
  imported_at: string | null;
  quality: string | null;
  warnings: string[];
}

export interface Security {
  code: string;
  name: string;
  market: "A" | "HK";
  sw_l1?: string;
  company_id: string;
  a_code?: string;
  hk_code?: string;
  py?: string;
}

export interface Pivot {
  periods: string[];
  items: { item: string; pct: boolean; values: (number | null)[] }[];
}

export interface StockPayload {
  security: Security;
  meta: { generated_at: string; 数据日期: FinMeta["meta"]["数据日期"]; 基准年: number; "E1~E3年份": number[] };
  main: Row | null;
  quarterly: Row | null;
  hits: { view: FinView; label: string; detail: string }[];
  pbroe: Frame;
  realisation: Frame;
  annual: Pivot;
  quarters: Pivot;
  chip: { main: Row; series: Frame | null; holders: Frame | null } | null;
  /** A 股估值按最新收盘联动（后端算好；缺行情时为 null） */
  live?: LiveValuation | null;
}

export interface LiveValuation {
  a_code: string;
  date: string;
  close: number;
  snap_date: string;
  snap_close: number;
  snap_close_date: string;
  /** 总市值比例 = 价格比例 × 股本比例；疑似除权又无法确认股本时为 null，数字沿用快照 */
  ratio: number | null;
  price_ratio: number;
  share_ratio: number | null;
  fallback: boolean;
  ex_rights: { date: string; prev_date: string; change: number }[];
  same_day: boolean;
  market_cap: number | null;
  PB: number | null;
  动态PE: number | null;
  预测股息率: number | null;
  process: string;
  notes: string[];
}

export interface WindowStat {
  freq: "M" | "Q";
  points: number;
  start: string | null;
  end: string | null;
  current: number | null;
  percentile: number | null;
  min: number | null;
  max: number | null;
  median: number | null;
  note?: string;
}

export type Valuation =
  | { ok: true; code: string; freq: "M" | "Q"; source: string; series: [string, number][]; windows: { "5y": WindowStat; all: WindowStat }; current_date?: string }
  | { ok: false; reason: string };

export interface SearchResult {
  stocks: Security[];
  apps: { id: string; label: string; path: string }[];
  datasets: { id: string; label: string }[];
  research?: { company: string; code: string | null; vault: string; industry: string; rating: string }[];
  docs?: { id: string; title: string; type: string; company_name: string; company_code: string; industry: string; date: string; missing: boolean }[];
}

export function rowsOf(f: Frame | null | undefined): Row[] {
  if (!f) return [];
  return f.rows.map((r) => Object.fromEntries(f.columns.map((c, i) => [c, r[i]])));
}

export function useFinMeta() {
  return useQuery({ queryKey: [...FIN_KEY, "meta"], queryFn: () => api.get<FinMeta>("/api/fin/meta"), retry: false });
}

export function useFinView(view: FinView) {
  return useQuery({
    queryKey: [...FIN_KEY, "view", view],
    queryFn: () => api.get<ViewPayload>(`/api/fin/${view}`),
    retry: false,
    staleTime: 5 * 60_000,
  });
}

export function useStock(code: string) {
  return useQuery({
    queryKey: [...STOCK_KEY, code],
    queryFn: () => api.get<StockPayload>(`/api/stocks/${encodeURIComponent(code)}`),
    retry: false,
    placeholderData: keepPreviousData,
  });
}

export function useValuation(code: string) {
  return useQuery({
    queryKey: [...STOCK_KEY, code, "valuation"],
    queryFn: () => api.get<Valuation>(`/api/stocks/${encodeURIComponent(code)}/valuation`),
    retry: false,
    staleTime: 10 * 60_000,
  });
}

export function useSearch(q: string) {
  return useQuery({
    queryKey: ["search", q],
    queryFn: () => api.get<SearchResult>(`/api/search?q=${encodeURIComponent(q)}`),
    enabled: q.trim().length > 0,
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  });
}
