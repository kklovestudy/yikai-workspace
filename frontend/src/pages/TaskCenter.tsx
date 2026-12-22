import { useEffect, useRef, useState } from "react";
import { useLive } from "../api/events";
import { useRunLog, useTaskAction, useTasks } from "../api/hooks";
import type { RunInfo, TaskTypeInfo } from "../api/types";
import { duration, isActive, shortTime, STATUS_TEXT } from "../lib/tasks";

export function TaskCenter() {
  const { data, error, isLoading } = useTasks();
  const connected = useLive((s) => s.connected);
  const action = useTaskAction();
  const [open, setOpen] = useState<string | null>(null);

  if (error) return <div className="banner err">{(error as Error).message}</div>;
  if (isLoading || !data) return <div className="muted">加载中…</div>;
  const awaiting = data.runs.filter((r) => r.status === "awaiting_confirm");

  return (
    <>
      <div className="ph">
        <div>
          <h1>任务中心</h1>
          <div className="meta" style={{ marginTop: 6 }}>
            <span>手动触发；定时调度和错过补跑等 M1/M2 有日常定时任务时接入</span>
            <span className="row" style={{ gap: 6 }}>
              <span className={`dot ${connected ? "ok" : "g"}`} />
              {connected ? "实时推送已连接" : "实时推送未连接，正在重连…"}
            </span>
          </div>
        </div>
      </div>

      {action.error && <div className="banner err">{(action.error as Error).message}</div>}

      {awaiting.map((r) => (
        <ConfirmBanner key={r.id} run={r} busy={action.isPending} onAct={(kind) => action.mutate({ kind, id: r.id })} />
      ))}

      <div className="card">
        <div className="ch">
          <h3>任务</h3>
          <small>同一互斥组内排队，不同组可以同时跑</small>
        </div>
        <div className="list">
          {data.types.map((t) => (
            <TaskRow
              key={t.type}
              t={t}
              busy={action.isPending}
              onRun={(params) => action.mutate({ kind: "run", task: t.type, params })}
            />
          ))}
        </div>
      </div>

      <div className="card">
        <div className="ch">
          <h3>运行记录</h3>
          <small>每次运行结束写一行 JSON Lines 到本机环境目录 logs/</small>
        </div>
        {data.runs.length === 0 ? (
          <div className="muted">还没有运行过任务。</div>
        ) : (
          <table className="tbl">
            <thead>
              <tr>
                <th>开始</th>
                <th>任务</th>
                <th>状态</th>
                <th style={{ width: "34%" }}>进度与说明</th>
                <th>耗时</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.runs.map((r) => (
                <RunRows
                  key={r.id}
                  r={r}
                  open={open === r.id}
                  busy={action.isPending}
                  onToggle={() => setOpen(open === r.id ? null : r.id)}
                  onAct={(kind) => action.mutate({ kind, id: r.id })}
                />
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}

function TaskRow({ t, busy, onRun }: { t: TaskTypeInfo; busy: boolean; onRun: (p?: Record<string, unknown>) => void }) {
  const disabled = busy || !!t.disabled_reason || !!t.active_run;
  const why = t.disabled_reason ?? (t.active_run ? "上一次运行还没结束（或在等待确认）" : undefined);
  return (
    <div style={{ alignItems: "flex-start" }}>
      <div style={{ flex: 1 }}>
        <div className="row" style={{ gap: 8 }}>
          <b>{t.label}</b>
          <span className="pill b">互斥组 {t.group}</span>
          {t.active_run && <span className="pill a">进行中</span>}
        </div>
        <small>{t.description}</small>
        {t.disabled_reason && <div className="err-text">{t.disabled_reason}</div>}
      </div>
      <div className="row">
        {"warn" in t.params && (
          <button disabled={disabled} title={why ?? t.params.warn} onClick={() => onRun({ warn: true })}>
            运行（模拟警告）
          </button>
        )}
        {"force" in t.params && (
          <button disabled={disabled} title={why ?? t.params.force} onClick={() => onRun({ force: true })}>
            忽略检查运行
          </button>
        )}
        <button className="pri" disabled={disabled} title={why} onClick={() => onRun()}>
          运行
        </button>
      </div>
    </div>
  );
}

function ConfirmBanner({ run, busy, onAct }: { run: RunInfo; busy: boolean; onAct: (k: "confirm" | "cancel") => void }) {
  return (
    <div className="banner warn" style={{ alignItems: "flex-start" }}>
      <div style={{ flex: 1, display: "flex", flexDirection: "column", gap: 4 }}>
        <b>「{run.label}」校验为警告级，产出已暂存，当前数据没有切换</b>
        <ul className="warnlist">
          {run.warnings.map((w, i) => (
            <li key={i}>{w}</li>
          ))}
        </ul>
        <small>
          确认后直接生效暂存的这一份，不会重跑；取消会删掉暂存版本。
          {run.expires_at && ` ${shortTime(run.expires_at)} 前未确认将自动删除。`}
        </small>
      </div>
      <div className="sp">
        <button disabled={busy} onClick={() => onAct("cancel")}>取消并删除暂存</button>
        <button className="pri" disabled={busy} onClick={() => onAct("confirm")}>确认生效</button>
      </div>
    </div>
  );
}

function RunRows({
  r,
  open,
  busy,
  onToggle,
  onAct,
}: {
  r: RunInfo;
  open: boolean;
  busy: boolean;
  onToggle: () => void;
  onAct: (k: "cancel" | "confirm") => void;
}) {
  const [cls, text] = STATUS_TEXT[r.status];
  const now = useNow(r.status === "running");
  const note = r.error ?? (r.summary || r.message);
  return (
    <>
      <tr className={open ? "open" : undefined}>
        <td className="num">{shortTime(r.started_at ?? r.created_at)}</td>
        <td>
          {r.label}
          {r.trigger === "recovered" && <small>（重启后恢复）</small>}
        </td>
        <td>
          <span className={`pill ${cls}`}>{r.cancel_requested && r.status === "running" ? "取消中" : text}</span>
        </td>
        <td>
          {r.status === "running" && (
            <div className="bar" aria-label={`进度 ${Math.round(r.progress)}%`}>
              <i style={{ width: `${r.progress}%` }} />
            </div>
          )}
          <small className={r.status === "failed" ? "err-text" : undefined}>{note}</small>
        </td>
        <td className="num">{duration(r, now)}</td>
        <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
          {(r.status === "queued" || r.status === "running") && (
            <button disabled={busy || r.cancel_requested} onClick={() => onAct("cancel")}>取消</button>
          )}
          <button className="ghost" onClick={onToggle} aria-expanded={open}>
            {open ? "收起" : "日志"}
          </button>
        </td>
      </tr>
      {open && (
        <tr className="detail">
          <td colSpan={6}>
            <RunDetail r={r} />
          </td>
        </tr>
      )}
    </>
  );
}

function RunDetail({ r }: { r: RunInfo }) {
  const { data: lines, isLoading } = useRunLog(r.id, true);
  const box = useRef<HTMLDivElement>(null);
  const live = isActive(r);
  useEffect(() => {
    // 运行中自动滚到最新一行
    if (live && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [lines, live]);
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {r.details.length > 0 && (
        <div className="banner err" style={{ flexDirection: "column", alignItems: "flex-start" }}>
          <b>阻断原因</b>
          <ul className="warnlist">
            {r.details.map((d, i) => (
              <li key={i}>{d}</li>
            ))}
          </ul>
        </div>
      )}
      {r.datasets.length > 0 && (
        <small>
          产出：
          {r.datasets.map((d) => `${d.dataset_id} ${d.version}${d.published ? "（已生效）" : "（暂存）"}`).join("，")}
        </small>
      )}
      <div className="logbox" ref={box}>
        {isLoading && <span className="muted">读取日志…</span>}
        {lines?.map((l, i) => (
          <div key={i} className={`lv-${l.level}`}>
            <span className="ts">{l.ts ? l.ts.slice(11, 19) : ""}</span> {l.text}
          </div>
        ))}
        {!isLoading && lines?.length === 0 && <span className="muted">没有日志</span>}
      </div>
    </div>
  );
}

/** 运行中每秒刷新一次耗时。 */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [active]);
  return now;
}
