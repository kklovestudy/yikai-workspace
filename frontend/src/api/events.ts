// 订阅 GET /api/events（SSE）：任务进度和日志直接写进查询缓存，数据集变化让相关查询失效重取。
// EventSource 断线会自动重连（后端给了 retry: 2000），重连后的 ready 事件触发一次整体重取。
import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { create } from "zustand";
import { appendLog, mergeRun } from "../lib/tasks";
import { BOARD_KEY } from "./board";
import { DOCS_KEY } from "./docs";
import { FIN_KEY, STOCK_KEY } from "./fin";
import { HOME_KEY } from "./home";
import { KB_KEY } from "./kb";
import { DATASETS_KEY, runLogKey, STATUS_KEY, TASKS_KEY } from "./hooks";
import type { LogLine, RunInfo, TasksOverview } from "./types";

export const useLive = create<{ connected: boolean; set: (v: boolean) => void }>((set) => ({
  connected: false,
  set: (connected) => set({ connected }),
}));

export function useEventStream() {
  const qc = useQueryClient();
  const setConnected = useLive((s) => s.set);
  useEffect(() => {
    const es = new EventSource("/api/events");
    let refetchTimer: number | undefined;
    // 运行状态变化会改变“任务是否可触发”，合并成一次重取，避免一秒几十次
    const refetchTypesSoon = () => {
      window.clearTimeout(refetchTimer);
      refetchTimer = window.setTimeout(() => qc.invalidateQueries({ queryKey: TASKS_KEY }), 300);
    };
    const resync = () => {
      void qc.invalidateQueries({ queryKey: BOARD_KEY });
      void qc.invalidateQueries({ queryKey: FIN_KEY });
      void qc.invalidateQueries({ queryKey: KB_KEY });
      void qc.invalidateQueries({ queryKey: TASKS_KEY });
      void qc.invalidateQueries({ queryKey: DATASETS_KEY });
      void qc.invalidateQueries({ queryKey: DOCS_KEY });
      void qc.invalidateQueries({ queryKey: HOME_KEY });
      void qc.invalidateQueries({ queryKey: STOCK_KEY });
    };

    es.addEventListener("ready", () => {
      setConnected(true);
      resync();
    });
    es.addEventListener("resync", resync);
    es.addEventListener("run", (e) => {
      const run = JSON.parse((e as MessageEvent).data) as RunInfo;
      const prev = qc.getQueryData<TasksOverview>(TASKS_KEY);
      const old = prev?.runs.find((r) => r.id === run.id);
      if (prev) qc.setQueryData<TasksOverview>(TASKS_KEY, { ...prev, runs: mergeRun(prev.runs, run) });
      if (!old || old.status !== run.status) {
        refetchTypesSoon();
        if (run.task === "docs.import" && run.status !== "queued" && run.status !== "running") {
          void qc.invalidateQueries({ queryKey: DOCS_KEY });
        }
        // 这几个任务写的是文件，不一定有新的数据集版本
        if (["fin.report", "fin.export", "fin.params"].includes(run.task) && !["queued", "running"].includes(run.status)) {
          void qc.invalidateQueries({ queryKey: FIN_KEY });
        }
      }
    });
    es.addEventListener("log", (e) => {
      const { run_id, ...line } = JSON.parse((e as MessageEvent).data) as LogLine & { run_id: string };
      // 只给已经展开过（缓存里有）的日志追加；没展开的等展开时整体取
      if (qc.getQueryData(runLogKey(run_id)) !== undefined) {
        qc.setQueryData<LogLine[]>(runLogKey(run_id), (old) => appendLog(old, line));
      }
    });
    es.addEventListener("dataset", () => {
      void qc.invalidateQueries({ queryKey: TASKS_KEY }); // 等待确认的结果可能因此过时，或回滚后又能确认
      void qc.invalidateQueries({ queryKey: DATASETS_KEY });
      void qc.invalidateQueries({ queryKey: BOARD_KEY });
      void qc.invalidateQueries({ queryKey: FIN_KEY });
      void qc.invalidateQueries({ queryKey: STOCK_KEY });
      void qc.invalidateQueries({ queryKey: KB_KEY });
      void qc.invalidateQueries({ queryKey: HOME_KEY });
      void qc.invalidateQueries({ queryKey: STATUS_KEY }); // 应用可用级别可能变了
    });
    es.onerror = () => setConnected(false);
    return () => {
      window.clearTimeout(refetchTimer);
      es.close();
      setConnected(false);
    };
  }, [qc, setConnected]);
}
