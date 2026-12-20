import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { SystemStatus } from "./types";

export const STATUS_KEY = ["system", "status"] as const;

export function useSystemStatus() {
  return useQuery({
    queryKey: STATUS_KEY,
    queryFn: () => api.get<SystemStatus>("/api/system/status"),
    refetchOnWindowFocus: true,
  });
}

export function useRefreshStatus() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: STATUS_KEY });
}
