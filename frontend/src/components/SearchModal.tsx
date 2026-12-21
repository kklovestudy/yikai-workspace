import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useSearch } from "../api/fin";

interface Item {
  key: string;
  group: string;
  label: string;
  sub?: string;
  go: string;
}

/** 全局搜索（Ctrl K）：股票（代码、名称、拼音首字母）、研究知识库里的公司、应用、数据集。 */
export function SearchModal({ onClose }: { onClose: () => void }) {
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const nav = useNavigate();
  const { data, isFetching, error } = useSearch(q);

  useEffect(() => {
    input.current?.focus();
  }, []);

  const items = useMemo<Item[]>(() => {
    if (!data || !q.trim()) return [];
    return [
      ...data.stocks.map((s) => ({
        key: `s:${s.code}`,
        group: "股票",
        label: `${s.name}  ${s.code}`,
        sub: [s.market === "HK" ? "港股" : "A股", s.sw_l1].filter(Boolean).join(" · "),
        go: `/stock/${encodeURIComponent(s.code)}`,
      })),
      ...(data.research ?? [])
        .filter((r) => !data.stocks.some((s) => s.code === r.code))
        .map((r) => ({
          key: `r:${r.vault}:${r.code}`,
          group: "研究",
          label: `${r.company}  ${r.code ?? ""}`,
          sub: [r.vault, r.industry, r.rating].filter(Boolean).join(" · "),
          go: `/stock/${encodeURIComponent(r.code ?? "")}?tab=res`,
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
  }, [data, q]);

  useEffect(() => {
    setSel(0);
  }, [items]);

  const open = (it: Item | undefined) => {
    if (!it) return;
    onClose();
    nav(it.go);
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") onClose();
    else if (e.key === "ArrowDown") {
      e.preventDefault();
      setSel((s) => Math.min(s + 1, items.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSel((s) => Math.max(s - 1, 0));
    } else if (e.key === "Enter") open(items[sel]);
  };

  let last = "";
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal search-modal" role="dialog" aria-label="全局搜索" onKeyDown={onKey}>
        <input
          ref={input}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="代码、名称或拼音首字母，如 600519、茅台、gzmt"
          aria-label="搜索"
        />
        <div className="res">
          {error && <p className="muted">搜索失败：{String((error as Error).message)}</p>}
          {!error && q.trim() && !isFetching && items.length === 0 && <p className="muted">没有匹配项。股票需要先在数据中心读取一次财务结果。</p>}
          {items.map((it, i) => {
            const head = it.group !== last ? <h4 key={`h:${it.group}`}>{it.group}</h4> : null;
            last = it.group;
            return [
              head,
              <button key={it.key} className={i === sel ? "on" : ""} onMouseEnter={() => setSel(i)} onClick={() => open(it)}>
                <span>{it.label}</span>
                {it.sub && <small>{it.sub}</small>}
              </button>,
            ];
          })}
        </div>
      </div>
    </div>
  );
}
