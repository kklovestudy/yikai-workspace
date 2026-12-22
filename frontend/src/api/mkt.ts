// 行情与汇率：/api/mkt/*、/api/stocks/{code}/quote。数据集 mkt.* 变化时随 STOCK_KEY / MKT_KEY 失效重取。
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { AddResult } from "../lib/watch";
import { STOCK_KEY } from "./fin";
import { TASKS_KEY } from "./hooks";
import type { Raw, Res, RunInfo } from "./types";

export const MKT_KEY = ["mkt"] as const;

export type FxInfo = Raw<"FxInfo">;
export type QuoteValuation = Raw<"QuoteValuation">;
export type HkBlock = Raw<"HkBlock">;
export type QuotePayload = Raw<"QuotePayload">;

export type MktSettings = Res<"MktConfig">;
export type MktStatusRow = Raw<"MktStatusRow">;
export type MktDatasetState = Raw<"MktDatasetState">;
export type MktStatus = Omit<Raw<"MktStatus">, "settings"> & { settings: MktSettings };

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

export function useWatch() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ code, on, group }: { code: string; on: boolean; group?: string }) => {
      const url = `/api/pool/watchlist/${encodeURIComponent(code)}`;
      return on ? api.put<Raw<"WatchState">>(url, { group: group ?? null }) : api.del<Raw<"WatchState">>(url);
    },
    onSettled: () => void qc.invalidateQueries({ queryKey: STOCK_KEY }),
  });
}

export function useMktSettings() {
  return useQuery({
    queryKey: [...STOCK_KEY, "mkt-settings"],
    queryFn: () => api.get<MktSettings & { groups: Record<string, string> }>("/api/mkt/settings"),
    retry: false,
    staleTime: 30_000,
  });
}

export type TrackRow = Raw<"TrackRow">;

/** 首页「核心跟踪」。 */
export function useTrack(enabled: boolean) {
  return useQuery({
    queryKey: [...STOCK_KEY, "track"],
    queryFn: () => api.get<Raw<"TrackPayload">>("/api/pool/track"),
    enabled,
    retry: false,
    staleTime: 60_000,
  });
}

/** 批量加自选：整批成功或整批不加。 */
export function useWatchBatch() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { codes: string[]; group: string }) => api.post<AddResult>("/api/pool/watchlist", b),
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
