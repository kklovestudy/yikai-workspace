import { describe, expect, it } from "vitest";
import { groupModels, isLoopbackUrl, probeAdvice } from "./gateway";

describe("isLoopbackUrl", () => {
  it("只认 127.0.0.1、localhost 和 ::1", () => {
    for (const u of ["http://127.0.0.1:3425/v1", " HTTP://LOCALHOST:1/v1", "http://[::1]:3425/v1", "http://127.0.0.1"]) {
      expect(isLoopbackUrl(u)).toBe(true);
    }
    for (const u of ["http://192.168.1.2:3425/v1", "http://127.0.0.1.evil.example/v1", "http://127.0.0.1@evil.example/v1", "http://127.1/v1", "", "127.0.0.1:3425"]) {
      expect(isLoopbackUrl(u)).toBe(false);
    }
  });
});

describe("groupModels", () => {
  it("路由组在最前，其余按来源分组", () => {
    const g = groupModels([
      { id: "group/w", kind: "group", provider: "group", label: "" },
      { id: "claude/a", kind: "model", provider: "claude", label: "" },
      { id: "openai/b", kind: "model", provider: "openai", label: "" },
      { id: "claude/c", kind: "model", provider: "claude", label: "" },
      { id: "x", kind: "model", provider: "", label: "" },
    ]);
    expect(g.map((x) => [x.label, x.ids])).toEqual([
      ["Magpie 路由组 · 自动切换与容灾", ["group/w"]],
      ["claude", ["claude/a", "claude/c"]],
      ["openai", ["openai/b"]],
      ["其他", ["x"]],
    ]);
  });
});

describe("probeAdvice", () => {
  it("需要 Key 时按网关类型提示", () => {
    expect(probeAdvice("auth_required", "magpie")).toContain("专用 Gateway Key");
    expect(probeAdvice("auth_required", "custom")).not.toContain("Magpie");
  });
  it("连不上时提示端口", () => {
    expect(probeAdvice("unreachable", "magpie")).toContain("3425");
    expect(probeAdvice("unreachable", "ollama")).toContain("11434");
  });
  it("连通时没有排查建议", () => {
    expect(probeAdvice("ok", "magpie")).toBe("");
  });
});
