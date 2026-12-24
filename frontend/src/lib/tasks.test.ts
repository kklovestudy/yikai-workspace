import { describe, expect, it } from "vitest";
import type { LogLine, RunInfo } from "../api/types";
import { appendLog, busyText, duration, filterLog, mergeRun, shortTime, splitChanges } from "./tasks";

function run(id: string, created_at: string, extra: Partial<RunInfo> = {}): RunInfo {
  return {
    id,
    task: "demo.sample",
    label: "演示",
    group: "demo",
    status: "running",
    trigger: "manual",
    params: {},
    created_at,
    started_at: null,
    finished_at: null,
    progress: 0,
    message: "",
    summary: "",
    error: null,
    details: [],
    warnings: [],
    datasets: [],
    cancel_requested: false,
    expires_at: null,
    stale: null,
    ...extra,
  };
}

describe("mergeRun", () => {
  it("新运行插到最前，已有的原地更新", () => {
    const a = run("a", "2026-12-20T09:00:00.000+08:00");
    const b = run("b", "2026-12-20T09:00:00.500+08:00");
    let list = mergeRun([], a);
    list = mergeRun(list, b);
    expect(list.map((r) => r.id)).toEqual(["b", "a"]);
    list = mergeRun(list, { ...a, status: "succeeded", progress: 100 });
    expect(list.map((r) => r.id)).toEqual(["b", "a"]);
    expect(list[1].status).toBe("succeeded");
  });

  it("超过上限时丢掉最旧的", () => {
    let list: RunInfo[] = [];
    for (let i = 0; i < 5; i++) list = mergeRun(list, run(`r${i}`, `2026-12-20T09:00:0${i}`), 3);
    expect(list.map((r) => r.id)).toEqual(["r4", "r3", "r2"]);
  });
});

describe("工具", () => {
  it("日志截断", () => {
    let lines = appendLog(undefined, { ts: null, level: "info", text: "1" }, 2);
    lines = appendLog(lines, { ts: null, level: "info", text: "2" }, 2);
    lines = appendLog(lines, { ts: null, level: "info", text: "3" }, 2);
    expect(lines.map((l) => l.text)).toEqual(["2", "3"]);
  });

  it("耗时与时间格式", () => {
    const r = run("a", "x", {
      started_at: "2026-12-20T09:00:00+08:00",
      finished_at: "2026-12-20T09:01:05+08:00",
    });
    expect(duration(r)).toBe("1 分 5 秒");
    expect(duration(run("b", "x"))).toBe("");
    expect(shortTime("2026-12-20T09:01:02.123+08:00")).toBe("12-20 09:01:02");
  });
});

it("按钮分清排队和运行，运行时带已用时间", () => {
  expect(busyText(run("a", "2026-12-23T13:22:00+08:00", { status: "queued" }))).toBe("排队中");
  const r = run("b", "2026-12-23T13:22:00+08:00", { started_at: "2026-12-23T13:22:00+08:00", progress: 10 });
  expect(busyText(r, Date.parse("2026-12-23T13:23:38+08:00"))).toBe("处理中 10% · 1 分 38 秒");
});

describe("任务中心的显示", () => {
  it("突出旧值 → 新值和变化百分比，其余文字原样", () => {
    expect(splitChanges("行情日倒退：2026-12-20 → 2026-12-18").filter((x) => x.hit).map((x) => x.text)).toEqual(["2026-12-20 → 2026-12-18"]);
    const s = "个股主表 80 只，比上次 100 只变化 -20.0%，请确认";
    expect(splitChanges(s).filter((x) => x.hit).map((x) => x.text)).toEqual(["-20.0%"]);
    expect(splitChanges(s).map((x) => x.text).join("")).toBe(s);
  });

  it("日志过滤：看警告时错误也在", () => {
    const l = (level: string) => ({ ts: "", level, text: level }) as LogLine;
    const all = [l("info"), l("warn"), l("error")];
    expect(filterLog(all, "warn").map((x) => x.level)).toEqual(["warn", "error"]);
    expect(filterLog(all, "error")).toHaveLength(1);
    expect(filterLog(all, "all")).toHaveLength(3);
  });
});
