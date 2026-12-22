// 财务筛选的名单表：点列头排序（再点反向，第三次回到默认顺序），点股票名进个股页并记住来源列表。
import { useNavigate } from "react-router-dom";
import type { Row } from "../api/fin";
import { fmt, signClass, type Col } from "../lib/fin";
import type { Pick } from "./Watch";
import { NO_GROUP } from "../lib/watch";
import { useListCtx } from "../store/listctx";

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
  render?: (key: string, r: Row) => React.ReactNode | undefined;
}

function PickBox({ pick, code, name }: { pick: Pick; code: string; name: string }) {
  const group = pick.groupOf(code);
  return (
    <input type="checkbox" className="pick" aria-label={`选中 ${name}`} disabled={!!group} checked={!!group || code in pick.picked}
      title={group ? `已在自选（${group}），改分组到个股页或数据中心` : "勾选后可以批量加入自选"} onChange={() => pick.toggle(code, name)} />
  );
}

export function FinTable({ rows, cols, sort, onSort, ctxLabel, ctxPath, limit = 600, pick, render }: Props) {
  const nav = useNavigate();
  const setCtx = useListCtx((s) => s.setCtx);
  const open = (code: string) => {
    setCtx({ label: ctxLabel, path: ctxPath, codes: rows.map((r) => String(r.code)) });
    nav(`/stock/${encodeURIComponent(code)}`);
  };
  const shown = rows.slice(0, limit);
  return (
    <>
      <div className="tw">
        <table className="ft">
          <thead>
            <tr>
              {cols.map((c) => (
                <th key={c.key} className={c.fmt === "text" ? "l" : ""} title={c.tip}
                  onClick={() => onSort(nextSort(sort, c.key))}>
                  {c.label}
                  {sort.key === c.key ? (sort.dir > 0 ? " ↑" : " ↓") : ""}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => (
              <tr key={`${r.code}-${i}`}>
                {cols.map((c) => {
                  const v = r[c.key];
                  const custom = render?.(c.key, r);
                  if (custom !== undefined) return <td key={c.key} className={c.fmt === "text" ? "l" : ""}>{custom}</td>;
                  if (c.key === "name") {
                    return (
                      <td key={c.key}>
                        {pick?.ready && <PickBox pick={pick} code={String(r.code)} name={String(v ?? r.code)} />}
                        <a onClick={() => open(String(r.code))}>{String(v ?? r.code)}</a>
                        <small>{String(r.code)}</small>
                        {pick?.groupOf(String(r.code)) && <span className="pill t" style={{ marginLeft: 4 }}>{pick.groupOf(String(r.code)) === NO_GROUP ? "自选" : pick.groupOf(String(r.code))}</span>}
                      </td>
                    );
                  }
                  return (
                    <td key={c.key} className={`${c.fmt === "text" ? "l" : ""} ${signClass(v, c.fmt)} ${c.fmt === "flag" ? "f1" : ""}`}>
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
