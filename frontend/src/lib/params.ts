// 参数页：找出和现在不同的取值。改回原值的不算改动。
import type { FinParams, ParamItem } from "../api/fin";

export function paramDiff(items: ParamItem[], edit: Record<string, string>): Record<string, string> {
  return Object.fromEntries(items.flatMap((i) => {
    const v = edit[i.key]?.trim();
    if (v === undefined || v === String(i.value)) return [];
    if (i.kind === "number" && v !== "" && Number(v) === Number(i.value)) return [];
    return [[i.key, v]];
  }));
}

export function bizDiff(now: FinParams["biz"], edit: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(edit).filter(([target, model]) => {
    const old = now.find((b) => b.code === target.toUpperCase() || b.name === target);
    return old ? old.model !== model : model !== "";
  }));
}
