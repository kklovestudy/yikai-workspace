// 导出 Excel：由“导出财务数据”任务写进工作区 exports/；《工作台.xlsx》在每次更新或重新计算后自动更新。
import { useState } from "react";
import { useExports } from "../api/fin";
import { ImportButton, LastRunNote } from "./ImportButton";

const KINDS: { key: string; note: string; ask?: string; must?: boolean }[] = [
  { key: "个股", note: "一家公司的全部科目、单季值、一致预期和行情快照", ask: "股票代码或简称", must: true },
  { key: "财务截面", note: "一个报告期的全部股票，默认最新一期", ask: "报告期，如 2026-09-30" },
  { key: "一致预期", note: "历次一致预期快照，默认全部股票", ask: "股票代码或简称" },
  { key: "行情", note: "一天的全部股票，默认最新一天", ask: "日期，如 2026-12-22" },
  { key: "全部指标", note: "全部股票的估值、叙事反算和筛选指标" },
  { key: "筹码结构", note: "主导与边际资金、季度结构、前十大流通股东、南向持股" },
  { key: "Wind取数表-日常", note: "重新生成一份空的取数表：一致预期、行情、全A代码表。改了 Wind 字段代码后用；成交额天数恢复为 120 天。到 Excel 里用 Wind 刷新并保存后，在数据中心登记" },
  { key: "Wind取数表-财报", note: "重新生成一份空的取数表：财务、财务-年报。改了 Wind 字段代码后用。到 Excel 里用 Wind 刷新并保存后，在数据中心登记" },
];

const size = (n: number) => (n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`);

export function ExportsTab() {
  const q = useExports();
  const [kind, setKind] = useState(KINDS[0].key);
  const [target, setTarget] = useState("");
  const k = KINDS.find((x) => x.key === kind)!;
  return (
    <>
      <LastRunNote tasks={["fin.export"]} />
      <div className="card">
        <div className="ch"><h3>导出 Excel</h3></div>
        <div className="fbar">
          <select value={kind} aria-label="导出内容" onChange={(e) => { setKind(e.target.value); setTarget(""); }}>
            {KINDS.map((x) => <option key={x.key}>{x.key}</option>)}
          </select>
          {k.ask && <input type="search" placeholder={k.must ? k.ask : `${k.ask}（可不填）`} aria-label="导出范围" value={target} onChange={(e) => setTarget(e.target.value)} />}
          <ImportButton task="fin.export" label="导出" tip="只读财务数据库" params={{ kind, target: target.trim() }} blocked={k.must && !target.trim() ? "先填股票" : ""} />
        </div>
        <div className="note">{k.note}。</div>
      </div>
      <div className="card">
        <div className="ch"><h3>已导出的文件</h3><small>存在工作区的 exports 文件夹；《工作台.xlsx》每次更新数据后自动换成新的</small></div>
        {q.error ? <div className="banner err">{(q.error as Error).message}</div>
          : !q.data ? <span className="muted">读取中…</span>
            : !q.data.files.length ? <span className="muted">还没有导出过</span> : (
              <table className="ft lt">
                <thead><tr><th>文件</th><th>大小</th><th>生成时间</th></tr></thead>
                <tbody>
                  {q.data.files.map((f) => (
                    <tr key={f.name}>
                      <td><a href={`/api/exports/${encodeURIComponent(f.name)}`} download>{f.name}</a></td>
                      <td>{size(f.size)}</td>
                      <td>{f.modified.slice(0, 16).replace("T", " ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
      </div>
    </>
  );
}
