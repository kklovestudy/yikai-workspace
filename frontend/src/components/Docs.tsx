// 文档库（技术设计 6.6）：拖入 PDF、Word、Markdown → 后端算指纹去重、从文件名识别公司 / 行业 / 日期 / 类型 →
// 在这里补填（类型必填，公司和行业至少填一项）→ 起任务 docs.import 复制进工作区 files/。
// 列表按公司、行业、日期、类型筛选，点“打开”用系统默认程序打开；原文没同步到本机时标“缺原文”。
import { useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import { uploadDoc, useCompanyDocs, useDocAction, useDocs, useImportDocs, type Doc, type DocMeta, type UploadInfo } from "../api/docs";
import { useTasks } from "../api/hooks";
import type { SearchResult } from "../api/fin";

const ACCEPT = ".pdf,.doc,.docx,.md";
const kb = (n: number) => (n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

export function metaProblem(m: DocMeta): string {
  if (!m.title.trim()) return "标题不能为空";
  if (!m.type) return "类型必填";
  if (!m.company_code.trim() && !m.company_name.trim() && !m.industry.trim()) return "公司和行业至少填一项";
  if (m.date && !/^\d{4}-\d{2}-\d{2}$/.test(m.date)) return "日期写成 YYYY-MM-DD";
  return "";
}

// ---------------------------------------------------------------- 元数据表单（导入和修改共用）
function MetaFields({ m, set, types, industries }: { m: DocMeta; set: (m: DocMeta) => void; types: string[]; industries: string[] }) {
  // 填了公司代码：按标的主数据补简称和申万行业（行业已填时不覆盖）
  const fillCompany = async () => {
    const q = m.company_code.trim();
    if (!q) return;
    try {
      const r = await api.get<SearchResult>(`/api/search?q=${encodeURIComponent(q)}`);
      const s = r.stocks[0];
      if (s) set({ ...m, company_code: s.code, company_name: m.company_name || s.name, industry: m.industry || s.sw_l1 || "" });
    } catch {
      /* 查不到就按用户填的原样保存 */
    }
  };
  return (
    <div className="docform">
      <label className="w2">标题<input value={m.title} onChange={(e) => set({ ...m, title: e.target.value })} /></label>
      <label>类型 *
        <select value={m.type} onChange={(e) => set({ ...m, type: e.target.value })}>
          <option value="">请选择</option>
          {types.map((t) => <option key={t}>{t}</option>)}
        </select>
      </label>
      <label>日期<input placeholder="YYYY-MM-DD" value={m.date} onChange={(e) => set({ ...m, date: e.target.value })} /></label>
      <label>公司代码<input placeholder="如 600887 / 2319.HK" value={m.company_code} onChange={(e) => set({ ...m, company_code: e.target.value })} onBlur={fillCompany} /></label>
      <label>公司简称<input value={m.company_name} onChange={(e) => set({ ...m, company_name: e.target.value })} /></label>
      <label>行业（申万一级）
        <input list="sw-l1" value={m.industry} onChange={(e) => set({ ...m, industry: e.target.value })} />
        <datalist id="sw-l1">{industries.map((s) => <option key={s} value={s} />)}</datalist>
      </label>
    </div>
  );
}

// ---------------------------------------------------------------- 导入弹窗
let nextKey = 1;
interface Pending {
  /** 稳定编号：上传是异步的，期间用户可能移除别的条目，按下标回写会写错行 */
  key: number;
  file: File;
  info?: UploadInfo;
  error?: string;
  meta: DocMeta;
}

function ImportDialog({ onClose, types, industries, preset }: { onClose: () => void; types: string[]; industries: string[]; preset?: Partial<DocMeta> }) {
  const [items, setItems] = useState<Pending[]>([]);
  const [over, setOver] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const imp = useImportDocs();
  const tasks = useTasks();
  const run = runId ? tasks.data?.runs.find((r) => r.id === runId) : undefined;
  const done = run && run.status !== "queued" && run.status !== "running";

  const add = async (files: FileList | File[]) => {
    const list = Array.from(files).map((f) => ({ f, key: nextKey++ }));
    const blank: DocMeta = { title: "", type: "", company_code: "", company_name: "", industry: "", date: "" };
    setItems((xs) => [...xs, ...list.map(({ f, key }) => ({ key, file: f, meta: { ...blank, title: f.name.replace(/\.[^.]+$/, "") } }))]);
    await Promise.all(
      list.map(async ({ f, key }) => {
        try {
          const info = await uploadDoc(f);
          const g = info.guess;
          const meta: DocMeta = {
            title: g.title, type: g.type, company_code: g.company_code, company_name: g.company_name, industry: g.industry, date: g.date,
            ...Object.fromEntries(Object.entries(preset ?? {}).filter(([, v]) => v)),
          };
          setItems((xs) => xs.map((x) => (x.key === key ? { ...x, info, meta } : x)));
        } catch (e) {
          setItems((xs) => xs.map((x) => (x.key === key ? { ...x, error: (e as Error).message } : x)));
        }
      }),
    );
  };
  const ready = items.filter((x) => x.info && !x.info.duplicate && !x.error);
  const problems = ready.map((x) => metaProblem(x.meta)).filter(Boolean);
  const submit = () =>
    imp.mutate(ready.map((x) => ({ upload_id: x.info!.upload_id, name: x.info!.name, meta: x.meta })), { onSuccess: (r) => setRunId(r.id) });

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal wide" role="dialog" aria-label="导入文档">
        <h3 style={{ margin: 0 }}>导入文档</h3>
        {!runId && (
          <div
            className={`dropzone${over ? " on" : ""}`}
            onDragOver={(e) => { e.preventDefault(); setOver(true); }}
            onDragLeave={() => setOver(false)}
            onDrop={(e) => { e.preventDefault(); setOver(false); void add(e.dataTransfer.files); }}
            onClick={() => input.current?.click()}
          >
            把 PDF、Word、Markdown 拖到这里（可多个），或点这里选择文件
            <input ref={input} type="file" multiple accept={ACCEPT} hidden onChange={(e) => e.target.files && void add(e.target.files)} />
          </div>
        )}
        <div className="docitems">
          {items.map((x) => (
            <div key={x.key} className="docitem">
              <div className="row" style={{ gap: 8 }}>
                <b>{x.file.name}</b>
                <small className="muted">{kb(x.file.size)}</small>
                <span style={{ marginLeft: "auto" }} />
                {!x.info && !x.error && <small className="muted">计算指纹、识别中…</small>}
                {x.error && <span className="pill c">{x.error}</span>}
                {x.info?.duplicate && <span className="pill a">重复文件，已在库：{x.info.duplicate.title}</span>}
                {!runId && <button onClick={() => setItems((xs) => xs.filter((y) => y.key !== x.key))}>移除</button>}
              </div>
              {x.info && !x.info.duplicate && (
                <>
                  <MetaFields m={x.meta} types={types} industries={industries} set={(m) => setItems((xs) => xs.map((y) => (y.key === x.key ? { ...y, meta: m } : y)))} />
                  {x.info.guess.basis.length > 0 && <small className="muted">识别依据：{x.info.guess.basis.join("；")}</small>}
                  {metaProblem(x.meta) && <small className="dn">{metaProblem(x.meta)}</small>}
                </>
              )}
            </div>
          ))}
        </div>
        {imp.error && <div className="banner err"><span>{(imp.error as Error).message}</span></div>}
        {run && (
          <div className={`banner ${run.status === "succeeded" ? "info" : run.status === "failed" ? "err" : "info"}`}>
            <span>{done ? (run.summary || run.message) : `导入中… ${Math.round(run.progress)}%`}{run.details.length ? `：${run.details.join("；")}` : ""}</span>
          </div>
        )}
        <div className="act">
          <small className="muted" style={{ marginRight: "auto" }}>原文复制进工作区 files/，不做文字识别；类型必填，公司和行业至少填一项。</small>
          <button onClick={onClose}>{done ? "关闭" : "取消"}</button>
          {!runId && (
            <button className="pri" disabled={!ready.length || problems.length > 0 || imp.isPending} onClick={submit} title={problems[0] ?? ""}>
              导入 {ready.length} 份
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- 修改弹窗
function EditDialog({ doc, onClose, types, industries }: { doc: Doc; onClose: () => void; types: string[]; industries: string[] }) {
  const [m, setM] = useState<DocMeta>({ title: doc.title, type: doc.type, company_code: doc.company_code, company_name: doc.company_name, industry: doc.industry, date: doc.date });
  const act = useDocAction();
  const p = metaProblem(m);
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal wide" role="dialog" aria-label="修改文档信息">
        <h3 style={{ margin: 0 }}>修改文档信息</h3>
        <small className="muted">{doc.path}</small>
        <MetaFields m={m} set={setM} types={types} industries={industries} />
        {act.error && <div className="banner err"><span>{(act.error as Error).message}</span></div>}
        <div className="act">
          {p && <small className="dn" style={{ marginRight: "auto" }}>{p}</small>}
          <button onClick={onClose}>取消</button>
          <button className="pri" disabled={!!p || act.isPending} onClick={() => act.mutate({ kind: "patch", id: doc.id, meta: m }, { onSuccess: onClose })}>保存</button>
        </div>
      </div>
    </div>
  );
}

function DeleteDialog({ doc, onClose }: { doc: Doc; onClose: () => void }) {
  const act = useDocAction();
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-label="删除文档">
        <h3 style={{ margin: 0 }}>从文档库删除？</h3>
        <p style={{ margin: 0 }}>「{doc.title}」会从列表里去掉，原文移进工作区 files/.trash/，需要时可以从那里找回。</p>
        {act.error && <div className="banner err"><span>{(act.error as Error).message}</span></div>}
        <div className="act">
          <button onClick={onClose}>取消</button>
          <button className="pri" disabled={act.isPending} onClick={() => act.mutate({ kind: "delete", id: doc.id }, { onSuccess: onClose })}>删除</button>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- 列表
function DocTable({ docs, types, industries, compact }: { docs: Doc[]; types: string[]; industries: string[]; compact?: boolean }) {
  const act = useDocAction();
  const [edit, setEdit] = useState<Doc | null>(null);
  const [del, setDel] = useState<Doc | null>(null);
  return (
    <>
      {act.error && <div className="banner err"><span>{(act.error as Error).message}</span></div>}
      <div className="tw">
        <table className="ft">
          <thead>
            <tr>
              <th className="l nos">日期</th>
              <th className="l nos">标题</th>
              <th className="l nos">类型</th>
              {!compact && <th className="l nos">公司</th>}
              <th className="l nos">行业</th>
              <th className="nos">大小</th>
              <th className="nos" />
            </tr>
          </thead>
          <tbody>
            {docs.map((d) => (
              <tr key={d.id}>
                <td className="l">{d.date || <small className="muted">{d.imported_at.slice(0, 10)} 导入</small>}</td>
                <td className="l">{d.title}{d.missing && <> <span className="pill a" title="docs_index.json 已同步，但 files/ 里没有原文">缺原文</span></>}</td>
                <td className="l">{d.type}</td>
                {!compact && <td className="l">{d.company_name}{d.company_code && <small className="muted"> {d.company_code}</small>}</td>}
                <td className="l">{d.industry}</td>
                <td>{kb(d.size)}</td>
                <td className="nos">
                  <button disabled={d.missing} title={d.missing ? "原文未同步到本机 files/ 目录" : "用系统默认程序打开"} onClick={() => act.mutate({ kind: "open", id: d.id })}>打开</button>{" "}
                  <button disabled={d.missing} onClick={() => act.mutate({ kind: "reveal", id: d.id })}>定位</button>{" "}
                  <button onClick={() => setEdit(d)}>修改</button>{" "}
                  <button onClick={() => setDel(d)}>删除</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {edit && <EditDialog doc={edit} types={types} industries={industries} onClose={() => setEdit(null)} />}
      {del && <DeleteDialog doc={del} onClose={() => setDel(null)} />}
    </>
  );
}

export function DocLibrary({ initialQ = "" }: { initialQ?: string }) {
  const { data, error } = useDocs();
  const [q, setQ] = useState(initialQ);
  const [type, setType] = useState("");
  const [ind, setInd] = useState("");
  const [from, setFrom] = useState("");
  const [open, setOpen] = useState(false);
  const docs = data?.docs ?? [];
  const inds = useMemo(() => [...new Set(docs.map((d) => d.industry).filter(Boolean))].sort(), [docs]);
  const shown = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return docs.filter((d) =>
      (!ql || [d.title, d.company_name, d.company_code, d.original_name].some((x) => (x || "").toLowerCase().includes(ql))) &&
      (!type || d.type === type) && (!ind || d.industry === ind) && (!from || (d.date || d.imported_at.slice(0, 10)) >= from));
  }, [docs, q, type, ind, from]);
  if (error) return <div className="banner err"><span>{(error as Error).message}</span></div>;
  return (
    <div className="card">
      <div className="fbar">
        <input type="search" placeholder="标题 / 公司 / 代码" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={type} onChange={(e) => setType(e.target.value)}><option value="">全部类型</option>{(data?.types ?? []).map((t) => <option key={t}>{t}</option>)}</select>
        <select value={ind} onChange={(e) => setInd(e.target.value)}><option value="">全部行业</option>{inds.map((t) => <option key={t}>{t}</option>)}</select>
        <label className="note">日期从 <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <span className="sp note">共 {shown.length} 份{data?.missing ? ` · ${data.missing} 份缺原文` : ""}</span>
        <button className="pri" onClick={() => setOpen(true)}>导入文档</button>
      </div>
      {docs.length === 0 ? (
        <p className="muted">文档库还是空的。点“导入文档”，把研报、纪要拖进来；原文会复制进工作区 files/。</p>
      ) : (
        <DocTable docs={shown} types={data?.types ?? []} industries={data?.industries ?? []} />
      )}
      {data?.missing ? <p className="note" style={{ margin: 0 }}>“缺原文”是文档索引已经随工作区同步过来，但这台电脑的 files/ 里还没有原文：把另一台电脑工作区里的 files/ 复制过来即可。</p> : null}
      {open && <ImportDialog types={data?.types ?? []} industries={data?.industries ?? []} onClose={() => setOpen(false)} />}
    </div>
  );
}

/** 个股页“研究”标签：这家公司的文档（A+H 两个代码都算）。 */
export function CompanyDocs({ code, name, industry }: { code: string; name?: string; industry?: string }) {
  const { data, error } = useCompanyDocs(code);
  const all = useDocs();
  const [open, setOpen] = useState(false);
  return (
    <div className="card">
      <div className="ch">
        <h3>相关纪要与研报</h3>
        <button onClick={() => setOpen(true)}>导入文档</button>
      </div>
      {error ? <div className="banner err"><span>{(error as Error).message}</span></div> : !data ? <small className="muted">读取中…</small> : data.docs.length === 0 ? (
        <small className="muted">文档库里还没有这家公司的文档。</small>
      ) : (
        <DocTable docs={data.docs} compact types={all.data?.types ?? []} industries={all.data?.industries ?? []} />
      )}
      {open && (
        <ImportDialog
          types={all.data?.types ?? []}
          industries={all.data?.industries ?? []}
          preset={{ company_code: code, company_name: name ?? "", industry: industry ?? "" }}
          onClose={() => setOpen(false)}
        />
      )}
    </div>
  );
}
