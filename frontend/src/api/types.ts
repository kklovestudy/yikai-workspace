// M0 先手写；接口稳定后改由 scripts/gen_api_types.py 从 OpenAPI 生成（技术设计第 8 节）。

export type SourceState = "ok" | "busy" | "missing" | "wrong_kind" | "unconfigured" | "error";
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

// ---- 任务中心 ----
export type RunStatus =
  | "queued"
  | "running"
  | "awaiting_confirm"
  | "succeeded"
  | "failed"
  | "cancelled";

export interface RunDataset {
  dataset_id: string;
  version: string;
  published: boolean;
}

export interface RunInfo {
  id: string;
  task: string;
  label: string;
  group: string;
  status: RunStatus;
  trigger: string;
  params: Record<string, unknown>;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  progress: number;
  message: string;
  summary: string;
  error: string | null;
  details: string[];
  warnings: string[];
  datasets: RunDataset[];
  cancel_requested: boolean;
  expires_at: string | null;
}

export interface TaskTypeInfo {
  type: string;
  label: string;
  group: string;
  description: string;
  params: Record<string, string>;
  active_run: string | null;
  disabled_reason: string | null;
}

export interface TasksOverview {
  types: TaskTypeInfo[];
  runs: RunInfo[];
}

export interface LogLine {
  ts: string | null;
  level: string;
  text: string;
}

// ---- 数据集 ----
export interface Manifest {
  dataset_id: string;
  version: string;
  created_at: string;
  host: string;
  task: string | null;
  run_id: string | null;
  rows: number | null;
  data_date: string | null;
  quality: string;
  warnings: string[];
  summary: string;
  files: string[];
  extra?: Record<string, unknown>;
}

export interface VersionInfo {
  version: string;
  created_at: string | null;
  rows: number | null;
  data_date: string | null;
  quality: string | null;
  summary: string;
}

export interface StagedInfo extends VersionInfo {
  run_id: string | null;
  task: string | null;
  warnings: string[];
}

export interface DatasetInfo {
  id: string;
  current: string | null;
  manifest: Manifest | null;
  switched_at: string | null;
  versions: VersionInfo[];
  staged: StagedInfo[];
  can_rollback: boolean;
}
