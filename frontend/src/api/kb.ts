// 研究知识库接口：/api/kb/*。数据集 kb.* 变化时随 dataset 事件失效重取。
import { useQuery } from "@tanstack/react-query";
import { api } from "./client";

export const KB_KEY = ["kb"] as const;

export interface KbVault {
  lib: string;
  root: string;
  folders: number;
  profiles: number;
  marginals: number;
  error: string | null;
}

export interface KbMetaBrief {
  scanned_at: string;
  today: string;
  companies: number;
  changes: number;
  catalysts: number;
  overdue: number;
  pending_companies: number;
  pending_items: number;
  settings: { stale_days: number; pending_levels: string[]; exclude: string[] };
  vaults: KbVault[];
}

export interface RatingRow {
  vault: string;
  folder: string;
  company: string;
  code: string | null;
  company_id: string | null;
  matched: boolean;
  industry: string;
  coverage_level: string;
  rating: string;
  rating_raw: string;
  rating_legacy: string;
  target_raw: string;
  target_mid: number | null;
  /** 折算到现价所在日口径的目标价；没有除权时等于 target_mid，折算不了为 null */
  target_adj?: number | null;
  target_factor?: number;
  target_blocked?: boolean;
  target_is_range: boolean;
  currency: string;
  currency_inferred: boolean;
  rating_date: string;
  last_updated: string;
  days_since_update: number | null;
  evidence_status: string;
  latest_change_date: string;
  latest_change_direction: string;
  latest_change_direction_raw: string;
  latest_change_title: string;
  n_changes: number;
  n_catalysts: number;
  n_overdue: number;
  path_profile: string;
  price: number | null;
  price_currency: string | null;
  upside: number | null;
  upside_note: string;
  price_date?: string | null;
  price_source?: string | null;
  secondary_code?: string | null;
  a_code?: string;
  fin?: FinCross | null;
}

export interface Section {
  key: string;
  title: string;
  md: string;
}

export interface Catalyst {
  vault: string;
  folder: string;
  company: string;
  code: string;
  event: string;
  date_raw: string;
  start: string;
  due: string;
  type: string;
  status: string;
  overdue: boolean;
  path: string;
  vault_dir?: string;
}

export interface Change {
  vault: string;
  folder: string;
  company: string;
  code: string;
  event_id: string;
  date: string;
  seq: number;
  title: string;
  heading: string;
  event: string;
  direction: string;
  direction_raw: string;
  evidence: string;
  revision: string;
  followup: string;
  followups: string[];
  format: string;
  path: string;
  vault_dir: string;
}

export interface PendingRow {
  vault: string;
  folder: string;
  company: string;
  code: string;
  group: string;
  item: string;
  detail: string;
  path: string;
}

export interface Profile extends Omit<RatingRow, "price" | "price_currency" | "upside" | "upside_note"> {
  price: number | null;
  price_currency: string | null;
  upside: number | null;
  upside_note: string;
  master_name: string;
  ticker_raw: string;
  secondary_code: string;
  target_low: number | null;
  target_high: number | null;
  path_marginal: string;
  vault_dir: string;
  anchor_note?: string;
  sections: Section[];
  catalysts: Catalyst[];
  pending: { group: string; item: string; detail: string }[];
}

export interface CompanyPayload {
  code: string;
  profiles: Profile[];
  timeline: Change[];
  orphan_pending: { vault: string; folder: string; group: string; item: string; detail: string }[];
  meta: KbMetaBrief;
}

export interface FollowupRow {
  vault: string;
  folder: string;
  company: string;
  code: string;
  date: string;
  title: string;
  event_id: string;
  path: string;
  n: number;
  point: string;
  vault_dir?: string;
}

const opt = { retry: false, staleTime: 60_000 } as const;

export function useKbRatings() {
  return useQuery({
    queryKey: [...KB_KEY, "ratings"],
    queryFn: () => api.get<{ rows: RatingRow[]; price_date: string | null; price_reason: string | null; meta: KbMetaBrief; fin_ready?: boolean }>("/api/kb/ratings"),
    ...opt,
  });
}

export function useKbCatalysts() {
  return useQuery({ queryKey: [...KB_KEY, "catalysts"], queryFn: () => api.get<{ rows: Catalyst[] }>("/api/kb/catalysts"), ...opt });
}

export function useKbFollowups() {
  return useQuery({ queryKey: [...KB_KEY, "followups"], queryFn: () => api.get<{ rows: FollowupRow[] }>("/api/kb/followups"), ...opt });
}

export function useKbPending() {
  return useQuery({
    queryKey: [...KB_KEY, "pending"],
    queryFn: () =>
      api.get<{ rows: PendingRow[]; no_profile: { lib: string; folders: string[] }[]; skipped: { lib: string; folders: string[] }[] }>("/api/kb/pending"),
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
  return api.post<{ ok: boolean }>("/api/kb/reveal", { vault, path });
}

export interface CoverageBrief {
  company: string;
  code: string | null;
  vault: string;
  coverage_level: string;
  rating: string;
  rating_raw: string;
  target_raw: string;
  currency: string;
  rating_date: string;
  latest_change_date: string;
  latest_change_direction: string;
  latest_change_title: string;
}

/** 财务筛选的“覆盖/评级”列：{代码: 覆盖摘要}（A 股代码、港股代码、公司 ID 都能查）。 */
export function useKbCoverage() {
  return useQuery({
    queryKey: [...KB_KEY, "coverage"],
    queryFn: () => api.get<{ ok: boolean; reason?: string; rows: Record<string, CoverageBrief> }>("/api/kb/coverage"),
    ...opt,
  });
}

export interface FinCross {
  hits: { view: string; label: string; detail: string }[];
  beat: string;
  beat_ratio: number | null;
  beat_period: string | null;
  pb: number | null;
  pbroe_pb_pct: number | null;
}

export function useKbRatingsPb(enabled: boolean) {
  return useQuery({
    queryKey: [...KB_KEY, "ratings-pb"],
    queryFn: () => api.get<{ ok: boolean; reason: string | null; rows: Record<string, { pct: number | null; current: number | null; freq: string }>; current_date: string | null }>("/api/kb/ratings/pb"),
    enabled,
    ...opt,
    staleTime: 10 * 60_000,
  });
}
