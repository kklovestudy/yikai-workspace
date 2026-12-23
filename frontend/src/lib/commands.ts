// Ctrl K 里输入 > 出现的命令：去某个页面、界面操作和不需要填参数的任务。
import type { TaskTypeInfo } from "../api/types";

export interface Command {
  key: string;
  group: "页面" | "界面" | "任务";
  label: string;
  sub?: string;
  /** 不能执行的原因 */
  disabled?: string | null;
  /** 任务类型 */
  task?: string;
  /** 要去的页面 */
  go?: string;
}

// 这几个要先填东西（选文件、选股票、改参数），去各自的页面做
const NEEDS_INPUT = ["docs.import", "fin.report", "fin.export", "fin.params"];

const PAGES: Command[] = ([
  ["/", "首页"], ["/board", "A股看板"], ["/screen", "财务筛选"], ["/screen?tab=quant", "量化策略"],
  ["/kb", "研究知识库"], ["/data", "数据中心"], ["/tasks", "任务中心"],
] as const).map(([go, label]) => ({ key: `go:${go}`, group: "页面", label, go }));

export const UI_COMMANDS: Command[] = [
  { key: "theme", group: "界面", label: "切换深色 / 浅色" },
  { key: "density", group: "界面", label: "切换表格密度" },
  { key: "rail", group: "界面", label: "收起 / 展开侧栏" },
];

export function commandsFor(q: string, types: TaskTypeInfo[]): Command[] {
  const s = q.replace(/^\s*[>＞]\s*/, "").trim().toLowerCase();
  const tasks = types
    .filter((t) => !NEEDS_INPUT.includes(t.type) && !t.type.startsWith("demo."))
    .map((t): Command => ({
      key: t.type, group: "任务", label: t.label, sub: t.description, task: t.type,
      disabled: t.disabled_reason ?? (t.active_run ? "上一次运行还没结束，或在等待确认" : null),
    }));
  return [...PAGES, ...tasks, ...UI_COMMANDS].filter((c) => !s || `${c.label} ${c.sub ?? ""}`.toLowerCase().includes(s));
}

export const isCommand = (q: string) => /^\s*[>＞]/.test(q);
