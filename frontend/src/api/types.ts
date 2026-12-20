// M0 先手写；接口稳定后改由 scripts/gen_api_types.py 从 OpenAPI 生成（技术设计第 8 节）。

export type SourceState = "ok" | "missing" | "wrong_kind" | "unconfigured" | "error";
export type AppLevel = "full" | "view" | "unavailable";

export interface SourceStatus {
  name: string;
  label: string;
  kind: "file" | "dir";
  hint: string;
  path: string | null;
  state: SourceState;
  mtime: string | null;
  detail: string | null;
}

export interface AppStatus {
  id: string;
  label: string;
  level: AppLevel;
  missing: string[];
}

export interface WorkspaceInfo {
  path: string;
  workspace_id: string;
  name: string;
}

export interface SystemStatus {
  version: string;
  program_dir: string;
  env_dir: string;
  port: number;
  dev: boolean;
  workspace: WorkspaceInfo | null;
  workspace_error: string | null;
  sources: SourceStatus[];
  apps: AppStatus[];
}

export interface BrowseEntry {
  name: string;
  path: string;
  is_dir: boolean;
  size: number | null;
  mtime: string | null;
}

export interface Listing {
  path: string | null;
  parent: string | null;
  entries: BrowseEntry[];
}

export interface WizardResult {
  ok: boolean;
  message: string;
}
