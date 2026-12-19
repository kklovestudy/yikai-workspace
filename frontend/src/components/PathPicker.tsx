// 统一的路径选择弹窗：后端 /api/os/browse 列目录，三个平台行为一致（技术设计 8、10.5）。
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Listing } from "../api/types";

interface Props {
  mode: "file" | "dir";
  title: string;
  initialPath?: string | null;
  onPick: (path: string) => void;
  onClose: () => void;
}

function parentOf(p: string | null | undefined): string | null {
  if (!p) return null;
  const m = p.replace(/[\\/]+$/, "").match(/^(.*)[\\/][^\\/]+$/);
  return m ? m[1] || "/" : null;
}

function fmtSize(n: number | null): string {
  if (n == null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export function PathPicker({ mode, title, initialPath, onPick, onClose }: Props) {
  const [listing, setListing] = useState<Listing | null>(null);
  const [input, setInput] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const go = async (path: string | null) => {
    setError(null);
    try {
      const qs = path ? `?path=${encodeURIComponent(path)}` : "";
      const l = await api.get<Listing>(`/api/os/browse${qs}`);
      setListing(l);
      setInput(l.path ?? "");
      setSelected(null);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  useEffect(() => {
    // 先试初始路径（文件就打开它所在的文件夹），不行就从根开始
    const start = initialPath ?? null;
    if (!start) {
      void go(null);
      return;
    }
    api
      .get<Listing>(`/api/os/browse?path=${encodeURIComponent(start)}`)
      .then((l) => {
        setListing(l);
        setInput(l.path ?? "");
      })
      .catch(() => go(parentOf(start)));
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const chosen = mode === "dir" ? (selected ?? listing?.path) : selected;

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal wide" role="dialog" aria-label={title}>
        <h2>{title}</h2>
        <div className="row">
          <button onClick={() => go(listing?.parent ?? null)} disabled={!listing?.path}>
            上一级
          </button>
          <input
            type="text"
            value={input}
            placeholder="输入完整路径后回车，例如 D:\\投研工作区"
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && go(input.trim() || null)}
          />
          <button onClick={() => go(input.trim() || null)}>前往</button>
        </div>
        {error && <div className="err-text">{error}</div>}
        <div className="fs">
          {listing?.entries.length === 0 && <div style={{ padding: 10 }} className="muted">（空文件夹）</div>}
          {listing?.entries.map((e) => (
            <button
              key={e.path}
              className={selected === e.path ? "sel" : ""}
              onClick={() => (e.is_dir ? (mode === "dir" ? setSelected(e.path) : go(e.path)) : mode === "file" && setSelected(e.path))}
              onDoubleClick={() => (e.is_dir ? go(e.path) : onPick(e.path))}
              disabled={!e.is_dir && mode === "dir"}
            >
              <span aria-hidden="true">{e.is_dir ? "📁" : "📄"}</span>
              <span>{e.name}</span>
              <small>{e.is_dir ? "" : fmtSize(e.size)}</small>
            </button>
          ))}
        </div>
        <small>
          {mode === "dir" ? "单击选中文件夹，双击进入；不选则使用当前所在文件夹。" : "双击文件夹进入，单击选中文件。"}
        </small>
        <div className="act">
          <span className="muted" style={{ marginRight: "auto", fontSize: 12, wordBreak: "break-all" }}>
            {chosen ?? ""}
          </span>
          <button onClick={onClose}>取消</button>
          <button className="pri" disabled={!chosen} onClick={() => chosen && onPick(chosen)}>
            选择
          </button>
        </div>
      </div>
    </div>
  );
}
