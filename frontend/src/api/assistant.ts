// 连接 AI 工具：/api/assistant。开放范围只在本机生效，配置文字由后端按本机路径生成。
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { Res } from "./types";

export type AssistantView = Res<"AssistantView">;
export type AssistantClient = Res<"AssistantClient">;

const KEY = ["assistant"] as const;

export function useAssistant() {
  return useQuery({ queryKey: KEY, queryFn: () => api.get<AssistantView>("/api/assistant"), retry: false });
}

export function useSaveAssistant() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { open?: string[]; update?: boolean }) => api.put<AssistantView>("/api/assistant", body),
    onSuccess: (v) => qc.setQueryData(KEY, v),
    onError: () => void qc.invalidateQueries({ queryKey: KEY }),
  });
}
