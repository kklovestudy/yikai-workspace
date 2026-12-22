// 本机 AI 模型网关：地址判断、模型分组、检测结果对应的排查建议。
import type { GatewayModel, GatewayPreset, ProbeStatus } from "../api/gateway";

export const PRESETS: { key: GatewayPreset; label: string; url: string | null }[] = [
  { key: "magpie", label: "Magpie 本机网关（推荐）", url: "http://127.0.0.1:3425/v1" },
  { key: "ollama", label: "Ollama 本地", url: "http://127.0.0.1:11434/v1" },
  { key: "custom", label: "自定义 OpenAI 兼容网关", url: null },
];

export const SLOTS: { key: string; label: string; hint: string }[] = [
  { key: "default", label: "主力（default）", hint: "分析、问答；推荐绑定路由组" },
  { key: "fast", label: "轻量（fast）", hint: "抽取、摘要" },
  { key: "local_only", label: "纯本地（local_only，可选）", hint: "工作台判断不了模型在哪里运行，请只绑定确定在本机跑的模型；Ollama 名字带 cloud 的是云端模型" },
];

/** 按文字取主机名，不用 new URL()：它会把 127.1 这类写法改成 127.0.0.1，和后端的判断不一致。 */
export function isLoopbackUrl(url: string): boolean {
  const m = /^https?:\/\/(\[[^\]]+\]|[^/:?#\\]+)(:\d+)?(\/|$)/i.exec(url.trim());
  return !!m && ["127.0.0.1", "localhost", "[::1]"].includes(m[1].toLowerCase());
}

export function groupModels(models: GatewayModel[]): { label: string; ids: string[] }[] {
  const out = new Map<string, string[]>();
  for (const m of models) {
    const label = m.kind === "group" ? "Magpie 路由组 · 自动切换与容灾" : m.provider || "其他";
    out.set(label, [...(out.get(label) ?? []), m.id]);
  }
  return [...out].map(([label, ids]) => ({ label, ids }));
}

export function probeAdvice(status: ProbeStatus, preset: GatewayPreset): string {
  if (status === "auth_required") {
    return preset === "magpie"
      ? "已发现本机 Magpie，请到 Magpie 新建一把专用 Gateway Key（建议仅授权给工作台要用的路由组），粘贴到下方后再检测。"
      : "请在这个网关里新建一把 Key，粘贴到下方后再检测。";
  }
  if (status === "unreachable") {
    if (preset === "magpie") return "请检查 Magpie 是否已启动、监听端口是否为 3425（在 Magpie 设置里改过端口的，地址要一起改）。";
    if (preset === "ollama") return "请检查 Ollama 是否已启动、监听端口是否为 11434。";
    return "请检查网关是否已启动，地址和端口是否正确。";
  }
  if (status === "invalid_response") return "请检查地址是否指向模型网关，通常以 /v1 结尾；也可能是端口被其他程序占用。";
  return "";
}
