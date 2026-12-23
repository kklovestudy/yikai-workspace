// 财务筛选、个股一页通、全局搜索接口：/api/fin/*、/api/stocks/*、/api/search。
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "./client";
import type { Raw } from "./types";

export const FIN_KEY = ["fin"] as const;
export const STOCK_KEY = ["stock"] as const;

export type FinView = ViewPayload["view"];
export type Cell = string | number | null;
export type Row = Record<string, Cell>;
export type Frame = Raw<"Frame">;
export type ViewPayload = Raw<"ViewPayload">;
export type FinMeta = Raw<"FinMeta">;
export type Security = Raw<"Security">;
export type Pivot = Raw<"Pivot">;
export type StockPayload = Raw<"StockPayload">;
export type LiveValuation = Raw<"LiveValuation">;
export type WindowStat = Raw<"WindowStat">;

export type Valuation = Raw<"ValuationOk"> | Raw<"ValuationNone">;
export type SearchResult = Raw<"SearchResult">;

export function rowsOf(f: Frame | null | undefined): Row[] {
  if (!f) return [];
  return f.rows.map((r) => Object.fromEntries(f.columns.map((c, i) => [c, r[i]])));
}

export type ReportItem = Raw<"ReportItem">;
export const REPORTS_KEY = [...FIN_KEY, "reports"];
export const EXPORTS_KEY = [...FIN_KEY, "exports"];

export function useReports() {
  return useQuery({ queryKey: REPORTS_KEY, queryFn: () => api.get<Raw<"ReportList">>("/api/reports") });
}

export function useExports() {
  return useQuery({ queryKey: EXPORTS_KEY, queryFn: () => api.get<Raw<"ExportList">>("/api/exports") });
}

export type FinParams = Raw<"FinParams">;
export type ParamItem = Raw<"ParamItem">;

export function useFinParams() {
  return useQuery({ queryKey: [...FIN_KEY, "params"], queryFn: () => api.get<FinParams>("/api/fin/params"), retry: false });
}

export function useFinMeta() {
  return useQuery({ queryKey: [...FIN_KEY, "meta"], queryFn: () => api.get<FinMeta>("/api/fin/meta"), retry: false });
}

export function useIndustry() {
  return useQuery({
    queryKey: [...FIN_KEY, "industry"],
    queryFn: () => api.get<Raw<"IndustryPayload">>("/api/fin/industry"),
    retry: false,
    staleTime: 5 * 60_000,
  });
}

export function useFinView(view: FinView) {
  return useQuery({
    queryKey: [...FIN_KEY, "view", view],
    queryFn: () => api.get<ViewPayload>(`/api/fin/${view}`),
    retry: false,
    staleTime: 5 * 60_000,
  });
}

// 不用 keepPreviousData：换股时宁可显示“读取中”，也不能把上一家的数字摆在这一家名下
export function useStock(code: string) {
  return useQuery({
    queryKey: [...STOCK_KEY, code],
    queryFn: () => api.get<StockPayload>(`/api/stocks/${encodeURIComponent(code)}`),
    retry: false,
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
