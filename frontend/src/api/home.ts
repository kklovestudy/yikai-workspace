// 首页每日驾驶舱：/api/home/brief；防旧财务库：/api/finance-db/guard。
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import { KB_KEY } from "./kb";
import type { Raw } from "./types";

export const HOME_KEY = ["home"] as const;

export type Freshness = Raw<"Freshness">;
export type CoverageRow = Raw<"CoverageRow">;
export type BriefCatalyst = Raw<"Catalyst">;
export type BriefChange = Raw<"BriefChange">;
export type DbGuard = Raw<"DbGuard">;
export type Brief = Raw<"Brief">;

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
