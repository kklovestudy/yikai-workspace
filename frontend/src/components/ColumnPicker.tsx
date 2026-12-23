// 名单的“列”菜单：勾掉不想看的列，按名单分开记在本机。导出 CSV 仍是全部列。
import type { Col } from "../lib/fin";
import { useUi } from "../store/ui";

const NONE: string[] = [];

export function useCols(view: string, cols: Col[]): Col[] {
  const hidden = useUi((s) => s.hidden[view]) ?? NONE;
  return hidden.length ? cols.filter((c) => c.key === "name" || !hidden.includes(c.key)) : cols;
}

export function ColumnPicker({ view, cols }: { view: string; cols: Col[] }) {
  const hidden = useUi((s) => s.hidden[view]) ?? NONE;
  const toggle = useUi((s) => s.toggleCol);
  const all = useUi((s) => s.showAllCols);
  const n = cols.filter((c) => hidden.includes(c.key)).length;
  return (
    <details className="colpick" onKeyDown={(e) => { if (e.key === "Escape") e.currentTarget.open = false; }}
      onBlur={(e) => { if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget as Node)) e.currentTarget.open = false; }}>
      <summary>列{n ? `（隐藏 ${n}）` : ""}</summary>
      <div>
        {cols.filter((c) => c.key !== "name").map((c) => (
          <label key={c.key} title={c.tip}><input type="checkbox" checked={!hidden.includes(c.key)} onChange={() => toggle(view, c.key)} /> {c.label}</label>
        ))}
        {n > 0 && <button onClick={() => all(view)}>全部显示</button>}
      </div>
    </details>
  );
}
