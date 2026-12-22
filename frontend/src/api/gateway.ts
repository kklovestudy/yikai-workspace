// 本机 AI 模型网关：/api/gateway/*。后端只返回脱敏后的 Key 信息。
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";

export type GatewayPreset = "magpie" | "ollama" | "custom";
export type ProbeStatus = "ok" | "auth_required" | "unreachable" | "invalid_response";
export type KeySource = "env" | "file" | "form" | "none";

export interface GatewayModel {
  id: string;
  kind: "group" | "model";
  provider: string;
  label: string;
}

export interface ProbeResult {
  status: ProbeStatus;
  message: string;
  base_url: string;
  models: GatewayModel[];
  groups: number;
  key_source: KeySource;
  key_ignored: boolean;
  checked_at: string;
}

export interface GatewayTestResult {
  ok: boolean;
  elapsed_ms: number;
  requested_model: string;
  actual_model: string;
  error: string;
  checked_at: string;
}

export interface GatewayView {
  enabled: boolean;
  preset: GatewayPreset;
  base_url: string;
  allow_remote: boolean;
  models: Record<string, string>;
  timeout_s: number;
  loopback: boolean;
  has_key: boolean;
  key_source: KeySource;
  key_masked: string;
  key_error: string | null;
  /** 本机密钥文件存在；可能是给另一个地址存的 */
  key_stored: boolean;
  audit_log: string;
  last_probe: { status: ProbeStatus; message: string; base_url: string; groups: number; models: number; checked_at: string } | null;
  last_test: GatewayTestResult | null;
}

export interface GatewayPatch {
  enabled?: boolean;
  preset?: GatewayPreset;
  base_url?: string;
  allow_remote?: boolean;
  models?: Record<string, string>;
  api_key?: string;
  clear_key?: boolean;
}

/** 页面上还没保存的连接参数；Key 留空时后端只对已保存的地址使用已保存的 Key。 */
export interface GatewayConn {
  preset: GatewayPreset;
  base_url: string;
  allow_remote: boolean;
  api_key?: string;
}

const GATEWAY_KEY = ["gateway"] as const;

export function useGateway() {
  return useQuery({ queryKey: GATEWAY_KEY, queryFn: () => api.get<GatewayView>("/api/gateway"), retry: false });
}

export function useSaveGateway() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (p: GatewayPatch) => api.put<GatewayView>("/api/gateway", p),
    onSuccess: (v) => qc.setQueryData(GATEWAY_KEY, v),
    onError: () => void qc.invalidateQueries({ queryKey: GATEWAY_KEY }),
  });
}

export function useProbeGateway() {
  return useMutation({ mutationFn: (c: GatewayConn) => api.post<ProbeResult>("/api/gateway/probe", c) });
}

export function useTestGateway() {
  return useMutation({
    mutationFn: (c: GatewayConn & { target: string }) => api.post<GatewayTestResult>("/api/gateway/test", c),
  });
}
