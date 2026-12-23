// 财务参数：读《参数设置.xlsx》，保存走“修改财务参数”任务，算完并通过检查才写回。
import { useState } from "react";
import { useFinParams, type FinParams, type ParamItem } from "../api/fin";
import { bizDiff, paramDiff } from "../lib/params";
import { ImportButton, LastRunNote } from "./ImportButton";

const TASK = "fin.params";

export function ParamsTab() {
  const q = useFinParams();
  if (q.error) return <div className="banner err">{(q.error as Error).message}</div>;
  if (!q.data) return <div className="card muted">读取中…</div>;
  return <Form d={q.data} />;
}

function Form({ d }: { d: FinParams }) {
  const [edit, setEdit] = useState<Record<string, string>>({});
  const [biz, setBiz] = useState<Record<string, string>>({});
  const [add, setAdd] = useState({ code: "", model: d.models[0] });
  const [ignore, setIgnore] = useState(false);
  const values = paramDiff(d.items, edit);
  const models = bizDiff(d.biz, biz);
  const n = Object.keys(values).length + Object.keys(models).length;
  const groups = [...new Set(d.items.map((i) => i.group))];
  const set = (k: string, v: string) => setEdit((e) => ({ ...e, [k]: v }));
  const added = Object.entries(models).filter(([c]) => !d.biz.some((b) => b.code === c));
  return (
    <>
      <LastRunNote tasks={[TASK]} />
      <div className="card">
        <div className="fbar">
          <span>{n ? `改了 ${n} 处，还没有保存` : "没有改动"}</span>
          <span className="sp" />
          {n > 0 && <button onClick={() => { setEdit({}); setBiz({}); }}>放弃改动</button>}
          <label><input type="checkbox" checked={ignore} onChange={(e) => setIgnore(e.target.checked)} /> 忽略数据检查的疑问</label>
          <ImportButton task={TASK} label="保存并重新计算" tip="先按新参数算一遍，通过检查后才保存" params={{ values, biz: models, ignore_checks: ignore }} blocked={n ? "" : "没有改动"} />
        </div>
        <div className="note">参数文件：{d.path}。保存后，上一版留在工作区 config 文件夹。Wind 字段代码仍在这个文件的《指标字典》页里改。</div>
      </div>
      {groups.map((g) => (
        <div className="card" key={g}>
          <div className="ch"><h3>{g}</h3></div>
          <table className="ft lt">
            <thead><tr><th>参数</th><th>取值</th><th>默认</th><th>说明</th></tr></thead>
            <tbody>
              {d.items.filter((i) => i.group === g).map((i) => (
                <tr key={i.key}>
                  <td>{i.name}{i.key in values && <span className="pill a">已改</span>}</td>
                  <td><Field i={i} v={edit[i.key] ?? String(i.value)} onChange={(v) => set(i.key, v)} /></td>
                  <td>{String(edit[i.key] ?? i.value) === String(i.default) ? <span className="muted">{String(i.default)}</span>
                    : <button className="ghost" title="改回默认" onClick={() => set(i.key, String(i.default))}>{String(i.default)}</button>}</td>
                  <td style={{ whiteSpace: "normal" }}><small className="muted">{i.note}</small></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      <div className="card">
        <div className="ch"><h3>商业模式</h3><small>个股报告按它拆解终局利润</small></div>
        <div className="fbar">
          <input type="search" placeholder="股票代码或简称" aria-label="新增公司" value={add.code} onChange={(e) => setAdd({ ...add, code: e.target.value })} />
          <select value={add.model} aria-label="新增公司的商业模式" onChange={(e) => setAdd({ ...add, model: e.target.value })}>
            {d.models.map((m) => <option key={m}>{m}</option>)}
          </select>
          <button disabled={!add.code.trim()} onClick={() => { setBiz((b) => ({ ...b, [add.code.trim()]: add.model })); setAdd({ ...add, code: "" }); }}>加入</button>
        </div>
        <table className="ft lt">
          <thead><tr><th>公司</th><th>代码</th><th>商业模式</th></tr></thead>
          <tbody>
            {added.map(([c, m]) => (
              <tr key={c}><td>{c} <span className="pill a">新增</span></td><td /><td>{m} <button className="ghost" onClick={() => setBiz((b) => Object.fromEntries(Object.entries(b).filter(([k]) => k !== c)))}>撤销</button></td></tr>
            ))}
            {d.biz.map((b) => (
              <tr key={b.code}>
                <td>{b.name}{b.code in models && <span className="pill a">已改</span>}</td>
                <td>{b.code}</td>
                <td>
                  <select value={biz[b.code] ?? b.model} aria-label={`${b.name || b.code}的商业模式`} onChange={(e) => setBiz((x) => ({ ...x, [b.code]: e.target.value }))}>
                    {[...new Set([b.model, ...d.models])].map((m) => <option key={m}>{m}</option>)}
                    <option value="">去掉分类</option>
                  </select>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Field({ i, v, onChange }: { i: ParamItem; v: string; onChange: (v: string) => void }) {
  if (i.kind === "bool") {
    return <select value={v} aria-label={i.name} onChange={(e) => onChange(e.target.value)}><option>是</option><option>否</option></select>;
  }
  return <input type="text" inputMode={i.kind === "number" ? "decimal" : undefined} aria-label={i.name} style={{ width: i.kind === "number" ? 90 : 260 }} value={v} onChange={(e) => onChange(e.target.value)} />;
}
