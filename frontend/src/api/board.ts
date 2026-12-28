// A股看板接口：/api/board（分页版本 + 关键信号）、/api/board/{page}（一个分页的序列、表格、图表元数据）。
import { useQuery } from "@tanstack/react-query";
import { api } from "./client";
import type { Res } from "./types";

export const BOARD_KEY = ["board"] as const;

export type PageKey = "overview" | "rotation" | "chips" | "style" | "topic";

export type BoardPageInfo = Omit<Res<"PageInfo">, "key"> & { key: PageKey };

export interface Tag {
  key: "hot" | "dip" | "mid" | "none";
  text: string;
}

export interface OddsSignal {
  title: string;
  date: string;
  spread: number | null;
  delta: number | null;
  rsi: number | null;
  pct: number | null;
  tag: Tag;
}

/** 生成看板时算好的关键信号（后端 modules/board/signals.py，口径同旧看板 computeSummary）。 */
export interface Signals {
  asof: string;
  thermo: { value: number; label: string; parts: { valuation: number; breadth: number; momentum: number } };
  anchor: { close: number | null; ma1250: number | null; dev: number | null; up_dist: number | null; near_upper: boolean };
  erp: { value: number | null; prev: number | null; pct: number | null; date: string | null };
  roll3y: number | null;
  rsi_w: { value: number | null; prev: number | null };
  logbias: {
    date: string | null;
    overheated: number;
    mainline: number;
    stoploss: number;
    total: number;
    stop_pct: number | null;
    prev_hot: number;
    prev_stop: number;
    hot_names: string[];
    stop_names: string[];
  };
  liquidity: { value: number | null; delta: number | null };
  odds: { g1: OddsSignal | null; g2: OddsSignal | null };
  dividend: { spread: number | null; band: string | null; key: string; pos: number | null; date: string | null } | null;
  liquor_pe: { pe: number; date: string; tag: string; line: number; dist: number } | null;
  boat: { base: number | null; med: number | null; lo: number | null; hi: number | null; n: number; verdict: string | null } | null;
}

export type Findings = Res<"Findings">;
export type Check = Res<"Check">;

export type SystemBrief = Res<"SystemBrief">;

export interface BoardIndex {
  pages: BoardPageInfo[];
  signals: Signals | null;
  source: { file: string; modified_at: string; size: number } | null;
  /** 核心结论（后端 modules/board/findings.py 读取时现算）；算不出来时为空，原因在 findings_error。 */
  findings: Findings | null;
  findings_error: string | null;
  /** 首页走势线和止损明细；和结论读的是同一份数据。 */
  trends: Res<"Trends"> | null;
  /** 投资体系结论，取自牛熊八段分页；旧引擎生成的分页没有。 */
  system?: SystemBrief | null;
}

export interface Panel {
  id: string;
  kind: "summary" | "chart" | "table" | "head" | "cards" | "custom";
  title: string;
  nav: string;
  desc?: string;
  note?: string;
  starts?: string[];
  default_start?: string;
  ymodes?: [string, string][];
  leads?: number[];
  half?: boolean;
  size?: "tall" | "xltall" | "huge";
  ylabel?: string;
}

export interface SeriesCol {
  freq: string;
  dates: string[];
  values: (number | null)[];
}

export interface BoardPage {
  id: string;
  key: PageKey;
  label: string;
  version: string;
  created_at: string;
  data_date: string | null;
  quality: string;
  warnings: string[];
  host: string;
  source: { file: string; modified_at: string; size: number } | null;
  engine: string | null;
  series: Record<string, SeriesCol>;
  tables: Record<string, { columns: { id: string; label: string }[]; rows: unknown[][] }>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  charts: { page: string; label: string; panels: Panel[]; meta: Record<string, any>; signals?: Signals };
}

export function useBoardIndex() {
  return useQuery({ queryKey: [...BOARD_KEY, "index"], queryFn: () => api.get<BoardIndex>("/api/board") });
}

export function useBoardPage(key: PageKey, enabled = true) {
  return useQuery({
    queryKey: [...BOARD_KEY, key],
    queryFn: () => api.get<BoardPage>(`/api/board/${key}`),
    enabled,
    staleTime: Infinity, // 新版本生效时由 SSE 的 dataset 事件让它失效
    retry: false,
  });
}
