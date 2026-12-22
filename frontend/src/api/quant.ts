// 量化策略接口：/api/quant。挂在 FIN_KEY 下面，数据集更新后跟着财务筛选一起重新取数。
import { useQuery } from "@tanstack/react-query";
import { api } from "./client";
import { FIN_KEY } from "./fin";
import type { Raw } from "./types";

export type QuantStrategy = Raw<"QuantStrategy">;

export function useQuantList() {
  return useQuery({ queryKey: [...FIN_KEY, "quant"], queryFn: () => api.get<Raw<"QuantList">>("/api/quant") });
}

export function useQuantStrategy(id: string | undefined) {
  return useQuery({
    queryKey: [...FIN_KEY, "quant", id],
    queryFn: () => api.get<QuantStrategy>(`/api/quant/${encodeURIComponent(id!)}`),
    enabled: !!id,
    retry: false,
  });
}
