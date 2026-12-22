// 统一的路径选择弹窗：后端 /api/os/browse 列目录，三个平台行为一致（技术设计 8、10.5）。
import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { Listing } from "../api/types";
import { ancestors } from "../lib/paths";

interface Props {
  mode: "file" | "dir";
  title: string;
  initialPath?: string | null;
  onPick: (path: string) => void;
  onClose: () => void;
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

  // 只采用最后一次请求的结果，避免先发后到的旧列表覆盖用户刚输入的位置
  const seq = useRef(0);
  const typed = useRef(false); // 用户已经在路径框里输入，初始列表到达时不要覆盖
  const browse = (path: string | null) =>
    api.get<Listing>(`/api/os/browse${path ? `?path=${encodeURIComponent(path)}` : ""}`);

  const show = (l: Listing, select: string | null = null, keepInput = false) => {
    setListing(l);
    if (!keepInput) setInput(l.path ?? "");
    setSelected(select);
  };

  const go = async (path: string | null, initial = false) => {
    const my = ++seq.current;
    if (!initial) typed.current = false;
    setError(null);
    try {
      const l = await browse(path);
      if (my === seq.current) show(l, null, initial && typed.current);
    } catch (e) {
      if (my === seq.current) setError((e as Error).message);
    }
  };

  useEffect(() => {
    // 从初始路径起逐级往上，打开第一个还存在的文件夹；都不在（盘拔了等）就回到盘符列表。
    // 初始路径是文件时，打开它所在的文件夹并选中它。
    let cancelled = false;
    const my = ++seq.current;
    const stale = () => cancelled || my !== seq.current;
    (async () => {
      const start = initialPath?.trim();
      for (const cand of start ? ancestors(start) : []) {
        try {
          const l = await browse(cand);
          if (stale()) return;
          show(l, cand !== start && l.entries.some((e) => e.path === start) ? start! : null, typed.current);
          return;
        } catch {
          // 试上一级
        }
      }
      if (!stale()) await go(null, true);
    })();
    return () => {
      cancelled = true;
    };
    // 只在弹窗打开时定位一次，之后由用户自己浏览
    // eslint-disable-next-line react-hooks/exhaustive-deps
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
            placeholder="输入完整路径后回车，例如 D:\投研工作区"
            onChange={(e) => {
              typed.current = true;
              setInput(e.target.value);
            }}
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
              // 和资源管理器一致：单击选中，双击进入文件夹（选文件模式下双击文件直接选定）
              onClick={() => (e.is_dir ? mode === "dir" && setSelected(e.path) : setSelected(e.path))}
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
          {mode === "dir" ? "单击选中文件夹，双击进入；不选则使用当前所在的文件夹。" : "双击文件夹进入；单击选中文件，双击文件直接选定。"}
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
