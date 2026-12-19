// 数据源登记行：向导第二步和数据中心共用。
import { useState } from "react";
import { api } from "../api/client";
import { useRefreshStatus } from "../api/hooks";
import type { SourceStatus } from "../api/types";
import { PathPicker } from "./PathPicker";
import { SourceBadge } from "./Status";

export function SourceRow({ s }: { s: SourceStatus }) {
  const refresh = useRefreshStatus();
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async (path: string | null) => {
    setError(null);
    try {
      await api.put("/api/env/sources", { [s.name]: path });
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="wrow">
      <div>
        <b>{s.label}</b>
        <br />
        <small>{s.hint || s.name}</small>
      </div>
      <div>
        {s.path && <div style={{ wordBreak: "break-all", fontSize: 13 }}>{s.path}</div>}
        <SourceBadge state={s.state} />
        {error && <div className="err-text">{error}</div>}
      </div>
      <div className="row">
        <button onClick={() => setPicking(true)}>浏览…</button>
        {s.path && (
          <button className="ghost" onClick={() => save(null)} title="取消登记">
            清除
          </button>
        )}
      </div>
      {picking && (
        <PathPicker
          mode={s.kind}
          title={`选择${s.label}${s.kind === "dir" ? "所在文件夹" : "文件"}`}
          initialPath={s.path}
          onClose={() => setPicking(false)}
          onPick={(p) => {
            setPicking(false);
            void save(p);
          }}
        />
      )}
    </div>
  );
}

export function AddObsidianLib() {
  const refresh = useRefreshStatus();
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const add = async () => {
    setError(null);
    try {
      await api.post("/api/wizard/obsidian", { name: name.trim() });
      setName("");
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <div className="row" style={{ paddingTop: 10 }}>
      <input type="text" value={name} placeholder="Obsidian 库名，例如 食饮库" onChange={(e) => setName(e.target.value)} />
      <button disabled={!name.trim()} onClick={add}>
        添加 Obsidian 库
      </button>
      {error && <span className="err-text">{error}</span>}
    </div>
  );
}
