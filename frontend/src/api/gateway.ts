// 本机 AI 模型网关：/api/gateway/*。后端只返回脱敏后的 Key 信息。
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { Res } from "./types";

export type GatewayView = Res<"GatewayView">;
export type GatewayPreset = GatewayView["preset"];
export type ProbeResult = Res<"ProbeResult">;
export type ProbeStatus = ProbeResult["status"];
export type GatewayModel = Res<"ModelInfo">;
export type GatewayTestResult = Res<"TestResult">;
export type GatewayPatch = Partial<Res<"GatewayPatch">>;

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
