// 自选分组的纯函数：分组名、勾选、按分组筛。页面和单元测试共用。
import type { FinView } from "../api/fin";
import type { Raw } from "../api/types";

/** 和后端 workspace.py 的 WATCH_GROUPS 同一份，改一处要改两处。 */
export const WATCH_GROUPS = ["核心跟踪", "财报线索", "观察"];
export const ALL = "全部";
export const NO_GROUP = "未分组";

/** 勾选中的股票：代码 → 名称。 */
export type Picked = Record<string, string>;

export function togglePick(p: Picked, code: string, name: string): Picked {
  const next = { ...p };
  if (code in next) delete next[code];
  else next[code] = name;
  return next;
}

export function defaultGroup(view: FinView | "quant"): string {
  return view === "quarterly" ? "财报线索" : "观察";
}

interface PoolRow {
  pools: string[];
  group: string;
}

export function byGroup<T extends PoolRow>(rows: T[], g: string): T[] {
  if (g === ALL) return rows;
  return rows.filter((r) => r.pools.includes("自选") && (r.group || NO_GROUP) === g);
}

/** 每个分组几只；workspace.yaml 里手改出来的分组名排在固定分组后面。 */
export function groupCounts(rows: PoolRow[]): [string, number][] {
  const extra = [...new Set(rows.map((r) => r.group))].filter((g) => g && !WATCH_GROUPS.includes(g));
  return [ALL, ...WATCH_GROUPS, ...extra, NO_GROUP].map((g) => [g, byGroup(rows, g).length]);
}

export type AddResult = Raw<"WatchAdded">;

export function addedText(r: AddResult, group: string): string {
  return [
    r.added.length ? `已加入自选 ${r.added.length} 只（${group || NO_GROUP}）` : "",
    r.kept.length ? `${r.kept.length} 只本来就在自选里，已有的分组不变` : "",
  ].filter(Boolean).join("；");
}
