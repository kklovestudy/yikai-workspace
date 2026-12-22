// 研究知识库接口：/api/kb/*。数据集 kb.* 变化时随 dataset 事件失效重取。
import { useQuery } from "@tanstack/react-query";
import { api } from "./client";
import type { Raw } from "./types";

export const KB_KEY = ["kb"] as const;

export type KbVault = Raw<"KbVault">;
export type KbMetaBrief = Raw<"KbMetaBrief">;
export type RatingRow = Raw<"RatingRow">;
export type Section = Raw<"Section">;
export type Catalyst = Raw<"Catalyst">;
export type Change = Raw<"Change">;
export type PendingRow = Raw<"PendingRow">;
export type Profile = Raw<"Profile">;
export type CompanyPayload = Raw<"CompanyPayload">;
export type FollowupRow = Raw<"FollowupRow">;

const opt = { retry: false, staleTime: 60_000 } as const;

export function useKbRatings() {
  return useQuery({
    queryKey: [...KB_KEY, "ratings"],
    queryFn: () => api.get<Raw<"KbRatings">>("/api/kb/ratings"),
    ...opt,
  });
}

export function useKbCatalysts() {
  return useQuery({ queryKey: [...KB_KEY, "catalysts"], queryFn: () => api.get<Raw<"KbCatalysts">>("/api/kb/catalysts"), ...opt });
}

export function useKbFollowups() {
  return useQuery({ queryKey: [...KB_KEY, "followups"], queryFn: () => api.get<Raw<"KbFollowups">>("/api/kb/followups"), ...opt });
}

export function useKbPending() {
  return useQuery({
    queryKey: [...KB_KEY, "pending"],
    queryFn: () =>
      api.get<Raw<"KbPending">>("/api/kb/pending"),
    ...opt,
  });
}

export function useKbCompany(code: string) {
  return useQuery({
    queryKey: [...KB_KEY, "company", code],
    queryFn: () => api.get<CompanyPayload>(`/api/kb/company/${encodeURIComponent(code)}`),
    enabled: !!code,
    ...opt,
  });
}

/** Obsidian 打开原文：obsidian://open?vault=<库文件夹名>&file=<库内相对路径，去掉 .md> */
export function obsidianUrl(vaultDir: string, path: string): string {
  return `obsidian://open?vault=${encodeURIComponent(vaultDir)}&file=${encodeURIComponent(path.replace(/\.md$/i, ""))}`;
}

export function reveal(vault: string, path: string) {
  return api.post<Raw<"Ok">>("/api/kb/reveal", { vault, path });
}

export type CoverageBrief = Raw<"CoverageBrief">;

/** 财务筛选的“覆盖/评级”列：{代码: 覆盖摘要}（A 股代码、港股代码、公司 ID 都能查）。 */
export function useKbCoverage() {
  return useQuery({
    queryKey: [...KB_KEY, "coverage"],
    queryFn: () => api.get<Raw<"KbCoverage">>("/api/kb/coverage"),
    ...opt,
  });
}

export type FinCross = Raw<"FinCross">;

export function useKbRatingsPb(enabled: boolean) {
  return useQuery({
    queryKey: [...KB_KEY, "ratings-pb"],
    queryFn: () => api.get<Raw<"KbRatingsPb">>("/api/kb/ratings/pb"),
    enabled,
    ...opt,
    staleTime: 10 * 60_000,
  });
}
