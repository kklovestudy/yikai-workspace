// 个股和产业链报告：由“生成财务报告”任务写进工作区 reports/，这里列出和打开。
import { useState } from "react";
import { useReports, type ReportItem } from "../api/fin";
import { ImportButton, LastRunNote } from "./ImportButton";

const TASK = "fin.report";
const TIP = "按财务数据库现有数据生成，不改数据库；同一天再生成会覆盖";

const href = (r: ReportItem) => `/api/reports/${encodeURIComponent(r.name)}`;
const when = (r: ReportItem) => r.modified.slice(0, 16).replace("T", " ");

/** 个股页：生成这家公司的报告，打开最近一份。 */
export function StockReport({ code }: { code: string }) {
  const last = useReports().data?.reports.find((r) => r.code === code);
  return (
    <span className="row">
      <ImportButton task={TASK} label="生成报告" tip={TIP} plain params={{ kind: "stock", target: code }} />
      {last && <a href={href(last)} target="_blank" rel="noreferrer">打开报告（{when(last)}）</a>}
    </span>
  );
}

export function ReportsTab() {
  const q = useReports();
  const [stock, setStock] = useState("");
  const [chain, setChain] = useState("");
  const [title, setTitle] = useState("");
  return (
    <>
      <LastRunNote tasks={[TASK]} />
      <div className="card">
        <div className="ch"><h3>生成报告</h3></div>
        <div className="fbar">
          <input type="search" placeholder="股票代码或简称" aria-label="个股报告的股票" value={stock} onChange={(e) => setStock(e.target.value)} />
          <ImportButton task={TASK} label="生成个股报告" tip={TIP} params={{ kind: "stock", target: stock.trim() }} blocked={stock.trim() ? "" : "先填股票"} />
        </div>
        <div className="fbar">
          <input type="search" style={{ minWidth: 340 }} placeholder="申万一级行业，或 设备:北方华创,中微公司;材料:沪硅产业" aria-label="产业链报告的行业或分组" value={chain} onChange={(e) => setChain(e.target.value)} />
          <input type="search" placeholder="标题（可不填）" aria-label="产业链报告标题" value={title} onChange={(e) => setTitle(e.target.value)} />
          <ImportButton task={TASK} label="生成产业链报告" tip={TIP} params={{ kind: "chain", target: chain.trim(), title: title.trim() }} blocked={chain.trim() ? "" : "先填行业或公司分组"} />
        </div>
        <div className="note">按行业生成时取总市值最大的 30 家。自己分组写“组名:公司,公司;组名:公司”，公司用代码或简称。</div>
      </div>
      <div className="card">
        <div className="ch"><h3>已生成的报告</h3><small>存在工作区的 reports 文件夹</small></div>
        {q.error ? <div className="banner err">{(q.error as Error).message}</div>
          : !q.data ? <span className="muted">读取中…</span>
            : !q.data.reports.length ? <span className="muted">还没有报告</span> : (
              <table className="ft lt">
                <thead><tr><th>报告</th><th>类型</th><th>生成时间</th></tr></thead>
                <tbody>
                  {q.data.reports.map((r) => (
                    <tr key={r.name}>
                      <td><a href={href(r)} target="_blank" rel="noreferrer">{r.title}</a></td>
                      <td>{r.kind === "chain" ? "产业链" : "个股"}</td>
                      <td>{when(r)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
      </div>
    </>
  );
}
