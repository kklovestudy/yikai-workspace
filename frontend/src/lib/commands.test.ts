import { describe, expect, it } from "vitest";
import type { TaskTypeInfo } from "../api/types";
import { commandsFor, isCommand } from "./commands";

const t = (type: string, label: string, extra: Partial<TaskTypeInfo> = {}) =>
  ({ type, label, description: "", group: "x", params: {}, disabled_reason: null, active_run: null, ...extra }) as TaskTypeInfo;
const types = [
  t("mkt.fetch", "行情与汇率取数"),
  t("fin.params", "修改财务参数"),
  t("demo.sample", "演示任务"),
  t("board.build", "生成A股看板", { disabled_reason: "没有登记取数表" }),
];

describe("命令", () => {
  it("半角和全角的大于号都算命令", () => {
    expect(isCommand("> 取数")).toBe(true);
    expect(isCommand("＞取数")).toBe(true);
    expect(isCommand("茅台")).toBe(false);
  });

  it("要填参数的任务和演示任务不列出来", () => {
    const keys = commandsFor(">", types).map((c) => c.key);
    expect(keys).toContain("mkt.fetch");
    expect(keys).toContain("theme");
    expect(keys).not.toContain("fin.params");
    expect(keys).not.toContain("demo.sample");
  });

  it("按文字过滤，不能运行的带原因", () => {
    const r = commandsFor("> 看板", types);
    expect(r.map((c) => c.key)).toEqual(["go:/board", "board.build"]);
    expect(r[1].disabled).toBe("没有登记取数表");
  });
});
