// 名单页右上角的任务按钮，和上次没有完成时的提示。
import { Link } from "react-router-dom";
import { useTaskAction, useTasks } from "../api/hooks";
import { busyText } from "../lib/tasks";
import { useNow } from "../lib/useNow";

export function ImportButton({ task, label, tip, plain, params, blocked, ask }: { task: string; label: string; tip: string; plain?: boolean; params?: Record<string, unknown>; blocked?: string; ask?: string }) {
  const { data: tasks } = useTasks();
  const action = useTaskAction();
  const t = tasks?.types.find((x) => x.type === task);
  const run = t?.active_run ? tasks?.runs.find((r) => r.id === t.active_run) : undefined;
  const busy = !!run && (run.status === "queued" || run.status === "running");
  const now = useNow(run?.status === "running");
  const reason = t?.disabled_reason ?? (busy ? run!.message || "上一次还没结束" : run ? "上一次还没结束" : null) ?? (blocked || null);
  return (
    <span className="row">
      <button className={plain ? undefined : "pri"} disabled={!t || !!reason || action.isPending}
        title={reason ?? tip}
        onClick={() => { if (!ask || window.confirm(ask)) action.mutate({ kind: "run", task, params }); }}>
        {busy ? busyText(run!, now) : label}
      </button>
      {run?.status === "awaiting_confirm" && <Link to="/tasks">有警告等待确认 →</Link>}
      {action.error && <span className="err-text">{(action.error as Error).message}</span>}
    </span>
  );
}

export function LastRunNote({ tasks: names }: { tasks: string[] }) {
  const { data: tasks } = useTasks();
  const last = tasks?.runs.find((r) => names.includes(r.task));
  if (!last || last.status !== "failed") return null;
  return (
    <div className="banner err">
      <b>「{last.label}」没有完成</b>
      <span>{last.message}{last.details.length ? `：${last.details.slice(0, 2).join("；")}` : ""}。当前数据仍是上一份。</span>
      <span className="sp"><Link to="/tasks">看日志 →</Link></span>
    </div>
  );
}
