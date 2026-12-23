import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useSearch } from "../api/fin";
import { useTaskAction, useTasks } from "../api/hooks";
import { commandsFor, isCommand, type Command } from "../lib/commands";
import { useUi } from "../store/ui";
import { QuickFacts } from "./QuickFacts";

interface Item {
  key: string;
  group: string;
  label: string;
  sub?: string;
  go?: string;
  /** 股票：右边显示要点 */
  code?: string;
  cmd?: Command;
}

/** 全局搜索（Ctrl K）：股票（代码、名称、拼音首字母）、研究知识库里的公司、文档、应用、数据集；输入 > 执行命令。 */
export function SearchModal({ onClose }: { onClose: () => void }) {
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const nav = useNavigate();
  const cmdMode = isCommand(q);
  const { data, isFetching, error } = useSearch(cmdMode ? "" : q);
  const { data: tasks } = useTasks();
  const run = useTaskAction();
  const ui = useUi();

  useEffect(() => {
    input.current?.focus();
  }, []);

  const items = useMemo<Item[]>(() => {
    if (cmdMode) return commandsFor(q, tasks?.types ?? []).map((c) => ({ key: c.key, group: c.group, label: c.label, go: c.go, cmd: c }));
    if (!data || !q.trim()) return [];
    return [
      ...data.stocks.map((s) => ({
        key: `s:${s.code}`,
        group: "股票",
        label: `${s.name}  ${s.code}`,
        sub: [s.market === "HK" ? "港股" : "A股", s.sw_l1].filter(Boolean).join(" · "),
        go: `/stock/${encodeURIComponent(s.code)}`,
        code: s.code,
      })),
      ...(data.research ?? [])
        .filter((r) => !data.stocks.some((s) => s.code === r.code))
        .map((r) => ({
          key: `r:${r.vault}:${r.code ?? r.company}`,
          group: "研究",
          label: `${r.company}  ${r.code ?? ""}`,
          sub: [r.vault, r.industry, r.rating].filter(Boolean).join(" · "),
          // 没写代码的公司没有个股页，去知识库的评级表
          go: r.code ? `/stock/${encodeURIComponent(r.code)}?tab=res` : "/kb?tab=ratings",
          code: r.code ?? undefined,
        })),
      ...(data.docs ?? []).map((d) => ({
        key: `doc:${d.id}`,
        group: "文档",
        label: d.title,
        sub: [d.type, d.company_name || d.industry, d.date, d.missing ? "缺原文" : ""].filter(Boolean).join(" · "),
        go: `/kb?tab=docs&q=${encodeURIComponent(d.title)}`,
      })),
      ...data.apps.map((a) => ({ key: `a:${a.id}`, group: "应用", label: a.label, go: a.path })),
      ...data.datasets.map((d) => ({ key: `d:${d.id}`, group: "数据集", label: d.label, sub: d.id, go: "/data" })),
    ];
  }, [data, q, cmdMode, tasks]);

  useEffect(() => {
    setSel(0);
  }, [q, data]);
  const cur = items[Math.min(sel, items.length - 1)];
  useEffect(() => {
    list.current?.querySelector("button.on")?.scrollIntoView({ block: "nearest" });
  }, [sel]);

  /** 任务只选中、看清说明，真正运行要点右边的按钮（或按 Ctrl 回车），免得手快启动写库或耗额度的任务。 */
  const runTask = (c: Command) => {
    if (!c.task || c.disabled || run.isPending) return;
    run.mutate({ kind: "run", task: c.task }, { onSuccess: () => { onClose(); nav("/tasks"); } });
  };
  const open = (it: Item | undefined, i: number) => {
    if (!it) return;
    if (it.cmd?.task) {
      setSel(i);
      return;
    }
    onClose();
    if (it.go) nav(it.go);
    else if (it.key === "theme") ui.setTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
    else if (it.key === "density") ui.setDensity(ui.density === "dense" ? "cozy" : "dense");
    else if (it.key === "rail") ui.toggleRail();
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") onClose();
    else if (e.key === "ArrowDown") {
      e.preventDefault();
      setSel((s) => Math.min(s + 1, items.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSel((s) => Math.max(s - 1, 0));
    } else if (e.key === "Enter" && e.target === input.current) {
      if (e.ctrlKey && cur?.cmd) runTask(cur.cmd);
      else open(cur, sel);
    }
  };

  const side = cur?.code || cur?.cmd?.task;
  let last = "";
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal search-modal" role="dialog" aria-label="全局搜索" onKeyDown={onKey}>
        <input
          ref={input}
          type="text"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="代码、名称或拼音首字母，如 600519、茅台、gzmt；输入 > 执行命令"
          aria-label="搜索"
        />
        <div className={side ? "split two" : "split"}>
          <div className="res" ref={list}>
            {error && !cmdMode && <p className="muted">搜索失败：{String((error as Error).message)}</p>}
            {cmdMode && items.length === 0 && <p className="muted">没有这个命令。</p>}
            {!cmdMode && !error && q.trim() && !isFetching && items.length === 0 && <p className="muted">没有匹配项。股票需要先在数据中心读取一次财务结果。</p>}
            {items.map((it, i) => {
              const head = it.group !== last ? <h4 key={`h:${it.group}`}>{it.group}</h4> : null;
              last = it.group;
              return [
                head,
                <button key={it.key} className={it === cur ? "on" : ""} onMouseMove={it.cmd ? undefined : () => setSel(i)} onClick={() => open(it, i)}>
                  <span>{it.label}</span>
                  {it.sub && <small>{it.sub}</small>}
                  {it.cmd?.disabled && <small>现在不能运行</small>}
                </button>,
              ];
            })}
          </div>
          {side && (
            <aside aria-label="预览">
              {cur?.code ? <QuickFacts code={cur.code} /> : cur?.cmd && (
                <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  <b>{cur.cmd.label}</b>
                  <small>{cur.cmd.sub}</small>
                  {cur.cmd.disabled && <small className="err-text">{cur.cmd.disabled}</small>}
                  {run.error && <small className="err-text">{(run.error as Error).message}</small>}
                  <button className="pri" disabled={!!cur.cmd.disabled || run.isPending} onClick={() => runTask(cur.cmd!)}>运行（Ctrl 回车）</button>
                </div>
              )}
            </aside>
          )}
        </div>
      </div>
    </div>
  );
}
