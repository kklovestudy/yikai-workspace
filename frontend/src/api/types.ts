// 接口类型：从 schema.gen.ts 取，不手写字段。后端改了模型就运行 scripts/gen_api_types.py，
// 对不上的地方由类型检查报出来。只有看板分页（图表数据的结构由 engine.py 决定）仍手写在 board.ts 里。
import type { components } from "./schema.gen";

type Schemas = components["schemas"];

/** 后端返回的模型总是带全部字段（有默认值的也会写出来），所以响应类型里没有可缺省的键。 */
type Full<T> = T extends (infer U)[] ? Full<U>[] : T extends object ? { [K in keyof T]-?: Full<T[K]> } : T;
export type Res<K extends keyof Schemas> = Full<Schemas[K]>;

/** 后端直接返回字典的接口（api/schemas.py）：带 ? 的键确实可能不出现，不能去掉。 */
export type Raw<K extends keyof Schemas> = Schemas[K];

export type SourceStatus = Res<"SourceStatus">;
export type SourceState = SourceStatus["state"];
export type AppStatus = Res<"AppStatus">;
export type AppLevel = AppStatus["level"];
export type WorkspaceInfo = Res<"WorkspaceInfo">;
export type SystemStatus = Res<"SystemStatus">;
export type BrowseEntry = Res<"Entry">;
export type Listing = Res<"Listing">;
export type WizardResult = Res<"WizardResult">;

// ---- 任务中心 ----
export type RunInfo = Res<"RunInfo">;
export type RunStatus = RunInfo["status"];
export type RunDataset = Res<"RunDataset">;
export type TaskTypeInfo = Res<"TaskTypeInfo">;
export type TasksOverview = Res<"TasksOverview">;
export type LogLine = Res<"LogLine">;

// ---- 数据集 ----
export type Manifest = Res<"Manifest">;
export type VersionInfo = Res<"VersionInfo">;
export type StagedInfo = Res<"StagedInfo">;
export type DatasetInfo = Res<"DatasetInfo">;
