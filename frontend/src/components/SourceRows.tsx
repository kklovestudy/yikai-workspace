// 数据源登记行：向导第二步和数据中心共用。
import { useState } from "react";
import { api } from "../api/client";
import { useRefreshStatus } from "../api/hooks";
import type { SourceStatus } from "../api/types";
import { baseName } from "../lib/paths";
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

  const remove = async () => {
    setError(null);
    try {
      await api.del(`/api/workspace/sources/${encodeURIComponent(s.name)}`);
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
        <SourceBadge state={s.state} detail={s.detail} />
        {error && <div className="err-text">{error}</div>}
      </div>
      <div className="row">
        <button onClick={() => setPicking(true)}>浏览…</button>
        {s.path && (
          <button className="ghost" onClick={() => save(null)} title="取消这台电脑上的登记">
            清除
          </button>
        )}
        {s.name.startsWith("obsidian:") && (
          <button className="ghost" onClick={remove} title="从工作区移除这个库">
            移除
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

/** 添加 Obsidian 库：先选库所在的文件夹，库名默认取文件夹名，可以改。 */
export function AddObsidianLib() {
  const refresh = useRefreshStatus();
  const [picking, setPicking] = useState(false);
  const [path, setPath] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const add = async () => {
    if (!path || !name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.post<{ name: string; is_vault: boolean | null }>("/api/wizard/obsidian", {
        name: name.trim(),
        path,
      });
      setNote(r.is_vault === false ? `已添加。提示：${path} 里没有 .obsidian 文件夹，请确认选的是库的根目录。` : "已添加");
      setPath(null);
      setName("");
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ paddingTop: 10, display: "flex", flexDirection: "column", gap: 8 }}>
      {path ? (
        <div className="row">
          <small style={{ wordBreak: "break-all", flex: "1 1 100%" }}>库文件夹：{path}</small>
          <small>库名</small>
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && add()}
            autoFocus
          />
          <button onClick={() => setPath(null)}>取消</button>
          <button className="pri" disabled={!name.trim() || busy} onClick={add}>
            添加
          </button>
        </div>
      ) : (
        <div className="row">
          <button onClick={() => setPicking(true)}>+ 添加 Obsidian 库…</button>
          <small>可以添加多个库，例如食饮库、医药库</small>
        </div>
      )}
      {error && <div className="err-text">{error}</div>}
      {note && !error && <small>{note}</small>}
      {picking && (
        <PathPicker
          mode="dir"
          title="选择 Obsidian 库的根目录（里面有 .obsidian 文件夹）"
          onClose={() => setPicking(false)}
          onPick={(p) => {
            setPicking(false);
            setPath(p);
            setName(baseName(p).slice(0, 40));
            setNote(null);
            setError(null);
          }}
        />
      )}
    </div>
  );
}
