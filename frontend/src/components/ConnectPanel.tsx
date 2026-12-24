// 数据中心“连接 AI 工具”：先选开放哪些内容，再选工具、复制配置。工作台不改别的软件的配置文件。
import { useState } from "react";
import { useAssistant, useSaveAssistant, type AssistantClient, type AssistantView } from "../api/assistant";

export function ConnectPanel() {
  const { data, error } = useAssistant();
  const n = data?.scopes.filter((s) => s.open).length ?? 0;
  return (
    <section className="card connect" aria-label="连接 AI 工具">
      <div className="ch">
        <h3>连接 AI 工具</h3>
        {data && <span className={`pill ${n ? "t" : "b"}`}>{n ? `已开放 ${n} 类内容` : "没有开放内容"}</span>}
      </div>
      <small className="muted">
        让 Codex、WorkBuddy、Pi、Claude 等支持 MCP 的工具查询你的研究笔记和公告，不能改你的笔记和财务数据库。工作台不用一直开着。
      </small>
      {error && <div className="banner err"><span>{(error as Error).message}</span></div>}
      {!data && !error && <small className="muted">读取中…</small>}
      {data && <Scopes v={data} />}
      {data && <Clients list={data.clients} />}
    </section>
  );
}

function Scopes({ v }: { v: AssistantView }) {
  const save = useSaveAssistant();
  const open = v.scopes.filter((s) => s.open).map((s) => s.key);
  const setScope = (key: string, on: boolean) => save.mutate({ open: on ? [...open, key] : open.filter((k) => k !== key) });
  return (
    <>
      <b>1 · 选择开放哪些内容</b>
      <div className="banner warn">
        <span>勾选后，AI 工具读到的内容会发给它背后的模型，多数在云端。笔记里抄录的研报原文、Wind 数字也会一起发出去。行情、财务数据、券商研报和调研纪要始终不开放。</span>
      </div>
      {save.error && <div className="banner err"><span>{(save.error as Error).message}</span></div>}
      {v.scopes.map((s) => (
        <label key={s.key}>
          <input type="checkbox" checked={s.open} disabled={save.isPending}
            onChange={(e) => setScope(s.key, e.target.checked)} />{" "}
          {s.label}
        </label>
      ))}
      <label>
        <input type="checkbox" checked={v.update.open} disabled={save.isPending}
          onChange={(e) => save.mutate({ update: e.target.checked })} />{" "}
        {v.update.label}
      </label>
      <small className="muted">可以在 AI 工具里设定时任务调用它。只更新本机数据；工作台没开时会在后台启动，没打开页面的话空闲 10 分钟后自己退出。</small>
      <small className="muted">对所有连接的工具同时生效，取消勾选后马上停止提供。每次查询记在 <span className="path">{v.log}</span>，不含内容。</small>
    </>
  );
}

function Clients({ list }: { list: AssistantClient[] }) {
  const [key, setKey] = useState(list[0].key);
  const c = list.find((x) => x.key === key) ?? list[0];
  return (
    <>
      <b>2 · 选择工具，复制配置</b>
      <div className="row">
        {list.map((x) => (
          <button key={x.key} className={x.key === c.key ? "pri" : ""} aria-pressed={x.key === c.key} onClick={() => setKey(x.key)}>{x.label}</button>
        ))}
      </div>
      <ol className="warnlist">{c.steps.map((s) => <li key={s}>{s}</li>)}</ol>
      {/* key 随工具变，换了工具就不再显示“已复制” */}
      {c.command && <Snippet key={`${c.key}-cmd`} title="命令（在 PowerShell 里运行）" action="复制命令" text={c.command} />}
      {c.snippet && <Snippet key={`${c.key}-all`} title={c.file ? `配置文件：${c.file}` : "配置"} action="复制配置" text={c.snippet} />}
      {c.entry && (
        <details>
          <summary>配置里已经有别的工具</summary>
          <p className="note" style={{ margin: "6px 0" }}>不要整份覆盖。把下面这段加到 <code>mcpServers</code> 的大括号里，和其他工具之间用英文逗号隔开。</p>
          <Snippet key={`${c.key}-one`} title="只加这一段" action="复制这一段" text={c.entry} />
        </details>
      )}
      <small className="muted">更新或移动工作台程序前，先退出已连接的工具，否则程序文件会被占用；程序换了文件夹后要重新复制配置。</small>
    </>
  );
}

function Snippet({ title, action, text }: { title: string; action: string; text: string }) {
  const [msg, setMsg] = useState("");
  const copy = () => navigator.clipboard.writeText(text)
    .then(() => setMsg("已复制"), () => setMsg("没有复制成功，请选中文字后按 Ctrl C"));
  return (
    <div className="snippet">
      <div className="row">
        <small>{title}</small>
        <small role="status" style={{ marginLeft: "auto" }}>{msg}</small>
        <button onClick={copy}>{action}</button>
      </div>
      <pre className="logbox">{text}</pre>
    </div>
  );
}
