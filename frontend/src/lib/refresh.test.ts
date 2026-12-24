import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ALL_ROOTS, createBatcher, createReadyGate, rootsForDataset } from "./refresh";

const names = (id: string) => rootsForDataset(id).map((k) => k.join("/")).sort();

describe("数据集变化只让相关的查询失效", () => {
  it("按领域挑", () => {
    expect(names("board.overview")).toEqual(["board", "datasets", "home", "system/status", "tasks"]);
    expect(names("mkt.daily_quote")).toEqual(["datasets", "home", "kb", "stock", "system/status", "tasks"]);
    expect(names("kb.company_profile")).toEqual(["datasets", "home", "kb", "stock", "system/status", "tasks"]);
    expect(names("fin.stock_main")).toEqual(["datasets", "fin", "home", "kb", "stock", "system/status", "tasks"]);
    expect(names("ref.security_master")).toEqual(["datasets", "docs", "fin", "home", "kb", "stock", "system/status", "tasks"]);
    expect(names("quant.pbroe")).toEqual(["datasets", "fin", "system/status", "tasks"]);
  });

  it("认不出的领域全部重取，不漏", () => {
    for (const root of ["board", "fin", "stock", "kb", "home", "docs", "datasets", "system/status"]) {
      expect(names("new.table")).toContain(root);
    }
    expect(names("")).toContain("board");
  });

  it("整体重取包括系统状态、投研助手和运行日志", () => {
    const all = ALL_ROOTS.map((k) => k.join("/"));
    for (const root of ["system/status", "assistant", "runlog", "tasks", "board", "docs"]) expect(all).toContain(root);
  });
});

describe("短时间内的多次变化合并成一次", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("一次任务发布多张表只重取一轮，每个键一次", () => {
    const got: string[] = [];
    const b = createBatcher((k) => got.push(k.join("/")));
    for (const id of ["fin.stock_main", "fin.quarterly", "ref.security_master"]) {
      b.add(rootsForDataset(id));
      vi.advanceTimersByTime(20);
    }
    expect(got).toEqual([]);
    vi.advanceTimersByTime(200);
    expect(got.sort()).toEqual(["datasets", "docs", "fin", "home", "kb", "stock", "system/status", "tasks"]);
  });

  it("事件一直不停也按时送出，不会一直往后推", () => {
    const flush = vi.fn();
    const b = createBatcher(flush);
    for (let i = 0; i < 5; i++) {
      b.add([["board"]]);
      vi.advanceTimersByTime(90);
    }
    expect(flush).toHaveBeenCalled();
  });

  it("页面卸载后不再触发", () => {
    const flush = vi.fn();
    const b = createBatcher(flush);
    b.add([["board"]]);
    b.dispose();
    vi.advanceTimersByTime(500);
    expect(flush).not.toHaveBeenCalled();
  });
});

describe("连上事件流之后要不要整体重取", () => {
  it("第一次连上不重取（页面刚取过），断线重连要", () => {
    const gate = createReadyGate();
    expect(gate.ready()).toBe(false);
    gate.lost();
    expect(gate.ready()).toBe(true);
  });

  it("第一次没连上、后来才连上的要重取", () => {
    const gate = createReadyGate();
    gate.lost();
    expect(gate.ready()).toBe(true);
  });
});
