import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { DatasetInfo, LogLine, RunInfo, SystemStatus, TasksOverview } from "./types";

export const STATUS_KEY = ["system", "status"] as const;
export const TASKS_KEY = ["tasks"] as const;
export const DATASETS_KEY = ["datasets"] as const;
export const runLogKey = (id: string) => ["runlog", id] as const;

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

// 任务和数据集靠 SSE 推送更新缓存（见 events.ts），这里不轮询
export function useTasks() {
  return useQuery({
    queryKey: TASKS_KEY,
    queryFn: () => api.get<TasksOverview>("/api/tasks"),
  });
}

export function useDatasets() {
  return useQuery({
    queryKey: DATASETS_KEY,
    queryFn: () => api.get<DatasetInfo[]>("/api/datasets"),
  });
}

export function useRunLog(id: string, enabled: boolean) {
  return useQuery({
    queryKey: runLogKey(id),
    queryFn: () => api.get<LogLine[]>(`/api/tasks/runs/${encodeURIComponent(id)}/log`),
    enabled,
    staleTime: Infinity, // 之后的日志行由 SSE 追加
  });
}

/** 任务操作：触发、取消、确认。成功后整体重取一次，SSE 慢一步也不会显示旧状态。 */
export function useTaskAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (a: { kind: "run"; task: string; params?: Record<string, unknown> } | { kind: "cancel" | "confirm"; id: string }) =>
      a.kind === "run"
        ? api.post<RunInfo>(`/api/tasks/${encodeURIComponent(a.task)}/run`, { params: a.params ?? {} })
        : api.post<RunInfo>(`/api/tasks/runs/${encodeURIComponent(a.id)}/${a.kind}`),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: TASKS_KEY });
      void qc.invalidateQueries({ queryKey: DATASETS_KEY });
    },
  });
}

export function useRollback() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.post<DatasetInfo>(`/api/datasets/${encodeURIComponent(id)}/rollback`),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: DATASETS_KEY });
      void qc.invalidateQueries({ queryKey: STATUS_KEY });
    },
  });
}

export interface DataGroup {
  key: string;
  label: string;
  action: string;
  where: "workspace" | "local";
  datasets: DatasetInfo[];
  last_run: string | null;
  last_ids: string[];
  can_rollback: boolean;
}

export function useDataGroups() {
  return useQuery({
    queryKey: [...DATASETS_KEY, "groups"],
    queryFn: () => api.get<{ groups: DataGroup[]; legacy: string[] }>("/api/datasets/groups"),
  });
}

export function useGroupRollback() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (key: string) => api.post<{ rolled_back: Record<string, string> }>(`/api/datasets/groups/${encodeURIComponent(key)}/rollback`),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: DATASETS_KEY });
      void qc.invalidateQueries({ queryKey: STATUS_KEY });
    },
  });
}

export interface DatasetSample {
  files: string[];
  file: string | null;
  total: number | null;
  dtypes?: Record<string, string>;
  columns: string[];
  rows: (string | number | null)[][];
}

export function useDatasetSample(id: string | null) {
  return useQuery({
    queryKey: [...DATASETS_KEY, "sample", id],
    queryFn: () => api.get<DatasetSample>(`/api/datasets/${encodeURIComponent(id!)}/sample?n=20`),
    enabled: !!id,
    retry: false,
  });
}
