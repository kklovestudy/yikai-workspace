// 文档库：/api/docs/*。导入走任务 docs.import，任务结束时（SSE run 事件）让 DOCS_KEY 失效重取。
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, uploadRaw } from "./client";
import { TASKS_KEY } from "./hooks";
import type { Raw, RunInfo } from "./types";

export const DOCS_KEY = ["docs"] as const;

export type DocCompany = Raw<"DocCompanyRef">;

export interface DocMeta {
  title: string;
  type: string;
  /** 关联的全部公司（第一家同时写进 company_code / company_name，兼容旧索引） */
  companies: DocCompany[];
  company_code: string;
  company_name: string;
  industry: string;
  date: string;
  note?: string;
}

export type Doc = Raw<"Doc">;
export type DocsPayload = Raw<"DocsPayload">;
export type UploadInfo = Raw<"UploadInfo">;

export function useDocs() {
  return useQuery({ queryKey: DOCS_KEY, queryFn: () => api.get<DocsPayload>("/api/docs"), retry: false, staleTime: 30_000 });
}

export function useCompanyDocs(code: string) {
  return useQuery({
    queryKey: [...DOCS_KEY, "company", code],
    queryFn: () => api.get<Raw<"CompanyDocs">>(`/api/docs/company/${encodeURIComponent(code)}`),
    enabled: !!code,
    retry: false,
    staleTime: 30_000,
  });
}

export function uploadDoc(file: File) {
  return uploadRaw<UploadInfo>(`/api/docs/upload?name=${encodeURIComponent(file.name)}`, file);
}

export function useImportDocs() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (items: { upload_id: string; name: string; meta: DocMeta }[]) => api.post<RunInfo>("/api/docs/import", { items }),
    onSettled: () => void qc.invalidateQueries({ queryKey: TASKS_KEY }),
  });
}

export function useDocAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (a: { kind: "open" | "reveal" | "delete"; id: string } | { kind: "patch"; id: string; meta: Partial<DocMeta> }): Promise<unknown> =>
      a.kind === "patch"
        ? api.patch<Raw<"DocRecord">>(`/api/docs/${encodeURIComponent(a.id)}`, a.meta)
        : a.kind === "delete"
          ? api.del<Raw<"DocRemoved">>(`/api/docs/${encodeURIComponent(a.id)}`)
          : api.post<Raw<"Ok">>(`/api/docs/${encodeURIComponent(a.id)}/${a.kind}`),
    onSettled: (_d, _e, a) => {
      if (a.kind === "patch" || a.kind === "delete") void qc.invalidateQueries({ queryKey: DOCS_KEY });
    },
  });
}

export function useDocText(id: string | null) {
  return useQuery({
    queryKey: [...DOCS_KEY, "text", id],
    queryFn: () => api.get<Raw<"DocText">>(`/api/docs/${encodeURIComponent(id!)}/text`),
    enabled: !!id,
    retry: false,
  });
}
