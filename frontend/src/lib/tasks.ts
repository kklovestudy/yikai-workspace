// 任务中心的纯函数：合并 SSE 推来的运行状态、状态文字、耗时。放这里便于 Vitest 测。
import type { LogLine, RunInfo, RunStatus } from "../api/types";

export const STATUS_TEXT: Record<RunStatus, [string, string]> = {
  queued: ["b", "排队中"],
  running: ["a", "运行中"],
  awaiting_confirm: ["a", "等待确认"],
  succeeded: ["t", "成功"],
  failed: ["c", "失败"],
  cancelled: ["b", "已取消"],
};

export const ACTIVE: RunStatus[] = ["queued", "running", "awaiting_confirm"];

export function isActive(r: RunInfo): boolean {
  return ACTIVE.includes(r.status);
}

/** 把一条运行的最新状态并进列表：已有的替换，新的插到前面；按创建时间倒序。 */
export function mergeRun(runs: RunInfo[], run: RunInfo, limit = 50): RunInfo[] {
  const out = runs.filter((r) => r.id !== run.id);
  out.push(run);
  out.sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0));
  return out.slice(0, limit);
}

/** 日志行追加并截断，避免长任务把页面撑爆。 */
export function appendLog(lines: LogLine[] | undefined, line: LogLine, keep = 2000): LogLine[] {
  const next = [...(lines ?? []), line];
  return next.length > keep ? next.slice(next.length - keep) : next;
}

export function duration(r: RunInfo, now: number = Date.now()): string {
  if (!r.started_at) return "";
  const start = Date.parse(r.started_at);
  const end = r.finished_at ? Date.parse(r.finished_at) : now;
  const s = Math.max(0, Math.round((end - start) / 1000));
  if (s < 60) return `${s} 秒`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m} 分 ${s % 60} 秒` : `${Math.floor(m / 60)} 小时 ${m % 60} 分`;
}

/** 按钮上的状态：排队和运行分开写，运行时带已用时间，看得出没有卡住。 */
export function busyText(r: RunInfo, now?: number): string {
  if (r.status === "queued") return "排队中";
  return [`处理中 ${Math.round(r.progress)}%`, duration(r, now)].filter(Boolean).join(" · ");
}

/** 2026-12-20T09:01:02.123+08:00 → 12-20 09:01:02（本地时间，接口给的就是本机时区）。 */
export function shortTime(iso: string | null): string {
  if (!iso) return "";
  const m = iso.match(/^\d{4}-(\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})/);
  return m ? `${m[1]} ${m[2]}` : iso;
}

/** 把警告里的“旧值 → 新值”和变化百分比拆出来，页面上突出显示。 */
export function splitChanges(text: string): { text: string; hit: boolean }[] {
  return text.split(/([^\s：，；]+ ?→ ?[^\s：，；]+|[+-]\d+(?:\.\d+)?%)/).map((t, i) => ({ text: t, hit: i % 2 === 1 })).filter((x) => x.text);
}

export type LogFilter = "all" | "warn" | "error";

/** 日志按级别过滤：“警告”包含错误。 */
export function filterLog(lines: LogLine[], f: LogFilter): LogLine[] {
  if (f === "all") return lines;
  return lines.filter((l) => l.level === "error" || (f === "warn" && l.level === "warn"));
}
