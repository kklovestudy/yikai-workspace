// 财务筛选的名单表：点列头排序（再点反向，第三次回到默认顺序），点股票名进个股页并记住来源列表；
// 点一行（或按 ↑↓）在右侧预览这一只。
import { useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import type { Row } from "../api/fin";
import { barWidth, fmt, rowKeys, signClass, type Col } from "../lib/fin";
import type { Pick } from "./Watch";
import { NO_GROUP } from "../lib/watch";
import { useListCtx } from "../store/listctx";
import { LIST_LIMIT, peekCode, stepCode, usePeek } from "../store/peek";

export interface SortState {
  key: string | null;
  dir: 1 | -1 | 0;
}

export function nextSort(s: SortState, key: string): SortState {
  if (s.key !== key) return { key, dir: -1 };
  if (s.dir === -1) return { key, dir: 1 };
  return { key: null, dir: 0 };
}

interface Props {
  rows: Row[];
  cols: Col[];
  sort: SortState;
  onSort: (s: SortState) => void;
  ctxLabel: string;
  ctxPath: string;
  limit?: number;
  /** 给了就在股票名前显示勾选框，已在自选的标出分组 */
  pick?: Pick;
  /** 主名单：表格填满窗口剩下的高度，并且可以选中一行预览 */
  main?: boolean;
  render?: (key: string, r: Row) => React.ReactNode | undefined;
}

function PickBox({ pick, code, name }: { pick: Pick; code: string; name: string }) {
  const group = pick.groupOf(code);
  return (
    <input type="checkbox" className="pick" aria-label={`选中 ${name}`} disabled={!!group} checked={!!group || code in pick.picked}
      title={group ? `已在自选（${group}），改分组到个股页或数据中心` : "勾选后可以批量加入自选"} onClick={(e) => e.stopPropagation()} onChange={() => pick.toggle(code, name)} />
  );
}

export function FinTable({ rows, cols, sort, onSort, ctxLabel, ctxPath, limit = LIST_LIMIT, pick, main, render }: Props) {
  const setCtx = useListCtx((s) => s.setCtx);
  // 真链接：Ctrl 点、中键能开新标签页，那种点法不该顺带换掉本页的预览
  const open = (e: React.MouseEvent) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey) e.stopPropagation();
    else setCtx({ label: ctxLabel, path: ctxPath, codes: rows.map((r) => String(r.code)) });
  };
  const shown = rows.slice(0, limit);
  const keys = rowKeys(shown);
  const body = useRef<HTMLTableSectionElement>(null);
  // 选中行只改标记，不重画整张表。行有变化（排序、筛选）时补一次
  useEffect(() => {
    if (!main) return;
    const codes = rows.slice(0, limit).map((r) => String(r.code));
    const mark = (selected: string | null, scroll: boolean) => {
      const cur = peekCode(codes, selected);
      for (const tr of body.current?.querySelectorAll<HTMLTableRowElement>("tr[data-code]") ?? []) {
        const on = tr.dataset.code === cur;
        if (on) tr.setAttribute("aria-selected", "true");
        else tr.removeAttribute("aria-selected");
        if (on && scroll) tr.scrollIntoView({ block: "nearest" });
      }
    };
    mark(usePeek.getState().code, false);
    const off = usePeek.subscribe((s) => mark(s.code, true));
    const key = (e: KeyboardEvent) => {
      if ((e.key !== "ArrowDown" && e.key !== "ArrowUp") || e.ctrlKey || e.altKey || e.metaKey) return;
      if ((e.target as HTMLElement).closest("input:not([type=checkbox]), select, textarea, [role=dialog]") || document.querySelector(".overlay")) return;
      const next = stepCode(codes, usePeek.getState().code, e.key === "ArrowDown" ? 1 : -1);
      if (!next) return;
      e.preventDefault();
      usePeek.getState().select(next);
    };
    window.addEventListener("keydown", key);
    return () => {
      off();
      window.removeEventListener("keydown", key);
    };
  }, [main, rows, limit]);
  return (
    <>
      <div className={main ? "tw tall" : "tw"}>
        <table className="ft">
          <thead>
            <tr>
              {cols.map((c) => (
                <th key={c.key} className={`${c.fmt === "text" ? "l" : ""} ${sort.key === c.key ? "sorted" : ""}`} title={c.tip}
                  aria-sort={sort.key === c.key ? (sort.dir > 0 ? "ascending" : "descending") : undefined}
                  onClick={() => onSort(nextSort(sort, c.key))}>
                  {c.label}
                  {sort.key === c.key ? (sort.dir > 0 ? " ↑" : " ↓") : ""}
                </th>
              ))}
            </tr>
          </thead>
          <tbody ref={body}>
            {shown.map((r, i) => (
              <tr key={keys[i]} data-code={String(r.code)} onClick={main ? () => usePeek.getState().select(String(r.code)) : undefined}>
                {cols.map((c) => {
                  const v = r[c.key];
                  const custom = render?.(c.key, r);
                  if (custom !== undefined) return <td key={c.key} className={c.fmt === "text" ? "l" : ""}>{custom}</td>;
                  if (c.key === "name") {
                    return (
                      <td key={c.key}>
                        {pick?.ready && <PickBox pick={pick} code={String(r.code)} name={String(v ?? r.code)} />}
                        <Link to={`/stock/${encodeURIComponent(String(r.code))}`} onClick={open}>{String(v ?? r.code)}</Link>
                        <small>{String(r.code)}</small>
                        {pick?.groupOf(String(r.code)) && <span className="pill t" style={{ marginLeft: 4 }}>{pick.groupOf(String(r.code)) === NO_GROUP ? "自选" : pick.groupOf(String(r.code))}</span>}
                      </td>
                    );
                  }
                  const w = barWidth(c.key, v);
                  return (
                    <td key={c.key} className={`${c.fmt === "text" ? "l" : ""} ${signClass(v, c.fmt)} ${c.fmt === "flag" ? "f1" : ""} ${w == null ? "" : "db"}`}
                      style={w == null ? undefined : { "--w": w } as React.CSSProperties}>
                      {fmt(v, c.fmt)}
                    </td>
                  );
                })}
              </tr>
            ))}
            {!rows.length && (
              <tr><td colSpan={cols.length} className="l muted">没有符合条件的股票</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {rows.length > limit && <small className="muted">只显示前 {limit} 行（共 {rows.length} 行），用上面的条件缩小范围，或导出看全部。</small>}
    </>
  );
}
