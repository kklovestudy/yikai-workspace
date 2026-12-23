// 文档库（技术设计 6.6）：拖入 PDF、Word、Markdown → 后端算指纹去重、从文件名识别公司 / 行业 / 日期 / 类型 →
// 在这里补填（类型必填，公司和行业至少填一项）→ 起任务 docs.import 复制进工作区 files/。
// 列表按公司、行业、日期、类型筛选，点“打开”用系统默认程序打开；原文没同步到本机时标“缺原文”。
import { useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import { uploadDoc, useCompanyDocs, useDocAction, useDocs, useDocText, useImportDocs, type Doc, type DocCompany, type DocMeta, type UploadInfo } from "../api/docs";
import { renderMd } from "../lib/md";
import { useTasks } from "../api/hooks";
import type { SearchResult } from "../api/fin";

const ACCEPT = ".pdf,.doc,.docx,.md";
const kb = (n: number) => (n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

export function metaProblem(m: DocMeta): string {
  if (!m.title.trim()) return "标题不能为空";
  if (!m.type) return "类型必填";
  if (!m.companies.length && !m.industry.trim()) return "公司和行业至少填一项";
  if (m.date && !/^\d{4}-\d{2}-\d{2}$/.test(m.date)) return "日期写成 YYYY-MM-DD";
  return "";
}

// ---------------------------------------------------------------- 元数据表单（导入和修改共用）
/** 公司清单：一篇文档可关联多家公司（行业对比、专家纪要常涉及 3–5 家）。输入代码或简称回车即按标的主数据补全。 */
function CompanyChips({ m, set }: { m: DocMeta; set: (m: DocMeta) => void }) {
  const [text, setText] = useState("");
  const [err, setErr] = useState("");
  const put = (companies: DocCompany[], industry?: string) =>
    set({ ...m, companies, company_code: companies[0]?.code ?? "", company_name: companies[0]?.name ?? "", industry: industry ?? m.industry });
  const add = async () => {
    const parts = text.split(/[\s,，、;；]+/).map((x) => x.trim()).filter(Boolean);
    if (!parts.length) return;
    let list = [...m.companies];
    let ind = m.industry;
    const miss: string[] = [];
    for (const q of parts) {
      try {
        const r = await api.get<SearchResult>(`/api/search?q=${encodeURIComponent(q)}`);
        const s0 = r.stocks[0];
        if (s0) {
          if (!list.some((c) => c.code === s0.code)) list = [...list, { code: s0.code, name: s0.name }];
          ind = ind || s0.sw_l1 || "";
        } else {
          miss.push(q);
          if (!list.some((c) => c.name === q)) list = [...list, { code: "", name: q }];
        }
      } catch {
        list = [...list, { code: "", name: q }];
      }
    }
    setErr(miss.length ? `标的主数据里没找到：${miss.join("、")}（按简称保存）` : "");
    setText("");
    put(list, ind);
  };
  return (
    <label className="w3">公司（可多家，回车添加）
      <span className="chips">
        {m.companies.map((c, i) => (
          <span key={`${c.code}-${c.name}`} className="pill b">
            {c.name || c.code}{c.code && <small> {c.code}</small>}
            <button type="button" className="ghost" aria-label="移除" onClick={() => put(m.companies.filter((_, j) => j !== i))}>×</button>
          </span>
        ))}
        <input value={text} placeholder={m.companies.length ? "再加一家…" : "代码或简称，如 600887 蒙牛"} onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void add(); } }} onBlur={() => void add()} />
      </span>
      {err && <small className="muted">{err}</small>}
    </label>
  );
}

function MetaFields({ m, set, types, industries }: { m: DocMeta; set: (m: DocMeta) => void; types: string[]; industries: string[] }) {
  return (
    <div className="docform">
      <label className="w2">标题<input value={m.title} onChange={(e) => set({ ...m, title: e.target.value })} /></label>
      <label>类型 *
        <select value={m.type} onChange={(e) => set({ ...m, type: e.target.value })}>
          <option value="">请选择</option>
          {types.map((t) => <option key={t}>{t}</option>)}
        </select>
      </label>
      <CompanyChips m={m} set={set} />
      <label>日期<input placeholder="YYYY-MM-DD" value={m.date} onChange={(e) => set({ ...m, date: e.target.value })} /></label>
      <label>行业（申万一级）
        <input list="sw-l1" value={m.industry} onChange={(e) => set({ ...m, industry: e.target.value })} />
        <datalist id="sw-l1">{industries.map((s) => <option key={s} value={s} />)}</datalist>
      </label>
    </div>
  );
}

/** 识别结果一行看完：没问题时默认收起表单，只在需要改的时候展开。 */
function MetaSummary({ m, onEdit }: { m: DocMeta; onEdit: () => void }) {
  return (
    <div className="row" style={{ gap: 8, flexWrap: "wrap", fontSize: 13 }}>
      <span className="pill t">{m.type}</span>
      {m.date && <span>{m.date}</span>}
      {m.companies.map((c) => <span key={c.code || c.name} className="pill b">{c.name || c.code}</span>)}
      {m.industry && <span className="muted">{m.industry}</span>}
      <button className="ghost" onClick={onEdit}>修改</button>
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
  /** 展开表单：识别结果有问题或用户点了“修改” */
  open?: boolean;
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
    const blank: DocMeta = { title: "", type: "", companies: [], company_code: "", company_name: "", industry: "", date: "" };
    setItems((xs) => [...xs, ...list.map(({ f, key }) => ({ key, file: f, meta: { ...blank, title: f.name.replace(/\.[^.]+$/, "") } }))]);
    await Promise.all(
      list.map(async ({ f, key }) => {
        try {
          const info = await uploadDoc(f);
          const g = info.guess;
          const pre = Object.fromEntries(Object.entries(preset ?? {}).filter(([, v]) => (Array.isArray(v) ? v.length : v))) as Partial<DocMeta>;
          let companies = g.companies?.length ? g.companies : g.company_code || g.company_name ? [{ code: g.company_code, name: g.company_name }] : [];
          // 从个股页导入：这家公司排第一，文件名里识别出的其他公司保留
          if (pre.companies?.length) companies = [...pre.companies, ...companies.filter((c) => !pre.companies!.some((p) => p.code && p.code === c.code))];
          const meta: DocMeta = {
            title: g.title, type: g.type, industry: pre.industry || g.industry, date: g.date,
            companies, company_code: companies[0]?.code ?? "", company_name: companies[0]?.name ?? "",
          };
          setItems((xs) => xs.map((x) => (x.key === key ? { ...x, info, meta } : x)));
        } catch (e) {
          setItems((xs) => xs.map((x) => (x.key === key ? { ...x, error: (e as Error).message } : x)));
        }
      }),
    );
  };
  const ready = items.filter((x) => x.info && !x.info.duplicate && !x.error);
  const setAllType = (t: string) => setItems((xs) => xs.map((x) => (x.info && !x.info.duplicate ? { ...x, meta: { ...x.meta, type: t } } : x)));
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
        {ready.length > 1 && !runId && (
          <div className="row" style={{ gap: 8, fontSize: 13 }}>
            <span className="muted">一次给全部设类型：</span>
            <select defaultValue="" onChange={(e) => e.target.value && setAllType(e.target.value)}>
              <option value="">选择…</option>
              {types.map((t) => <option key={t}>{t}</option>)}
            </select>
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
                  {x.open || metaProblem(x.meta) ? (
                    <MetaFields m={x.meta} types={types} industries={industries} set={(m) => setItems((xs) => xs.map((y) => (y.key === x.key ? { ...y, meta: m, open: true } : y)))} />
                  ) : (
                    <MetaSummary m={x.meta} onEdit={() => setItems((xs) => xs.map((y) => (y.key === x.key ? { ...y, open: true } : y)))} />
                  )}
                  {x.info.guess.basis.length > 0 && <small className="muted">识别依据：{x.info.guess.basis.join("；")}</small>}
                  {metaProblem(x.meta) && <small className="err-text">{metaProblem(x.meta)}</small>}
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
          <small className="muted" style={{ marginRight: "auto" }}>识别没问题的只显示一行，点“修改”再展开；类型必填，公司（可多家）和行业至少填一项。原文复制进工作区 files/。</small>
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
  const [m, setM] = useState<DocMeta>({ title: doc.title, type: doc.type, companies: doc.companies ?? [], company_code: doc.company_code, company_name: doc.company_name, industry: doc.industry, date: doc.date });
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
          {p && <small className="err-text" style={{ marginRight: "auto" }}>{p}</small>}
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

// ---------------------------------------------------------------- 页内预览
/** PDF 交给浏览器自带的查看器；Markdown 用和知识库一样的渲染（不执行原文里的 HTML）。Word 没有页内预览。 */
function PreviewDialog({ doc, onClose, onOpen }: { doc: Doc; onClose: () => void; onOpen: () => void }) {
  const md = useDocText(doc.ext === ".md" ? doc.id : null);
  const html = useMemo(() => (md.data ? renderMd(md.data.text, { vault: "", folder: "" }) : ""), [md.data]);
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal wide preview" role="dialog" aria-label="预览文档" style={{ width: "min(1100px, 100%)" }}>
        <div className="row" style={{ gap: 8, alignItems: "baseline" }}>
          <h3 style={{ margin: 0 }}>{doc.title}</h3>
          <small className="muted">{doc.type} · {doc.date || doc.imported_at.slice(0, 10)} · {(doc.companies ?? []).map((c) => c.name || c.code).join("、")}</small>
          <span style={{ marginLeft: "auto" }} />
          <button onClick={onOpen}>用默认程序打开</button>
          <button onClick={onClose}>关闭</button>
        </div>
        {doc.ext === ".pdf" ? (
          <iframe title={doc.title} src={`/api/docs/${encodeURIComponent(doc.id)}/raw`} style={{ width: "100%", height: "78vh", border: "1px solid var(--line)" }} />
        ) : md.error ? (
          <div className="banner err"><span>{(md.error as Error).message}</span></div>
        ) : !md.data ? <small className="muted">读取中…</small> : (
          /* 正文样式挂在 .kb 下；个股页打开时外层没有它 */
          <div className="kb">
            <div className="mdv onepager" style={{ maxHeight: "74vh", overflow: "auto" }} dangerouslySetInnerHTML={{ __html: html }} />
          </div>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- 列表
function DocTable({ docs, types, industries, compact }: { docs: Doc[]; types: string[]; industries: string[]; compact?: boolean }) {
  const act = useDocAction();
  const [edit, setEdit] = useState<Doc | null>(null);
  const [del, setDel] = useState<Doc | null>(null);
  const [peek, setPeek] = useState<Doc | null>(null);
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
                {!compact && <td className="l">{(d.companies ?? []).map((c, i) => <span key={i}>{i > 0 && "、"}{c.name || c.code}{c.code && <small className="muted"> {c.code}</small>}</span>)}</td>}
                <td className="l">{d.industry}</td>
                <td>{kb(d.size)}</td>
                <td className="nos">
                  {(d.ext === ".pdf" || d.ext === ".md") && <><button className="pri" disabled={d.missing} title="在页内预览" onClick={() => setPeek(d)}>预览</button>{" "}</>}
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
      {peek && <PreviewDialog doc={peek} onClose={() => setPeek(null)} onOpen={() => act.mutate({ kind: "open", id: peek.id })} />}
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
  const docs = useMemo(() => data?.docs ?? [], [data]);
  const inds = useMemo(() => [...new Set(docs.map((d) => d.industry).filter(Boolean))].sort(), [docs]);
  const shown = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return docs.filter((d) =>
      (!ql || [d.title, d.original_name, ...(d.companies ?? []).flatMap((c) => [c.name, c.code])].some((x) => (x || "").toLowerCase().includes(ql))) &&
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
          preset={{ companies: [{ code, name: name ?? "" }], industry: industry ?? "" }}
          onClose={() => setOpen(false)}
        />
      )}
    </div>
  );
}
