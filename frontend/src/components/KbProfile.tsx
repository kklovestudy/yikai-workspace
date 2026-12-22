// 公司档案（PRD 7 研究知识库）：上半部分是一页纸正文（按 8 节展示），下半部分是边际变化时间线。
// 个股页的“研究”标签和知识库里点开公司用的是同一个组件。
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { obsidianUrl, reveal, useKbCompany, type Change, type Profile, type Section } from "../api/kb";
import { ApiError } from "../api/client";
import { renderMd, type MdCtx } from "../lib/md";
import { dirClass, dirText, fmtDays, priceText, ratingClass, targetText, upsideText } from "../lib/kb";

const COLLAPSED = new Set(["evidence", "valuation", "entry", "log", "intro"]);

export function KbCompany({ code }: { code: string }) {
  const q = useKbCompany(code);
  if (q.isLoading) return <div className="card muted">读取研究档案…</div>;
  if (q.error) {
    const msg = q.error instanceof ApiError ? q.error.message : String(q.error);
    return (
      <div className="card">
        <h3>研究</h3>
        <div className="banner info"><span>{msg}</span><span className="sp"><Link to="/kb">去研究知识库 →</Link></span></div>
      </div>
    );
  }
  const d = q.data!;
  if (!d.profiles.length && !d.timeline.length) {
    return (
      <div className="card">
        <h3>研究</h3>
        <p className="muted" style={{ margin: 0 }}>
          已登记的 Obsidian 库里没有这家公司的公司主页或边际变化（只看库根第一层的“公司名_代码”目录）。
        </p>
        {d.orphan_pending.map((p, i) => (
          <div key={i} className="banner warn"><b>{p.group}</b><span>{p.item}：{p.detail}（{p.vault} / {p.folder}）</span></div>
        ))}
      </div>
    );
  }
  return (
    <div className="kb" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {d.profiles.length > 1 && (
        <div className="banner warn"><b>同一公司在 {d.profiles.length} 个库里都有主页</b><span>两份都显示，并已列入待补清单。</span></div>
      )}
      {d.profiles.map((p) => <ProfileCard key={`${p.vault}/${p.folder}`} p={p} />)}
      {!d.profiles.length && (
        <div className="banner warn"><b>待确认（缺主页）</b><span>这家公司只有边际变化，没有公司主页，无法判断覆盖档位。</span></div>
      )}
      <Timeline items={d.timeline} />
    </div>
  );
}

function OpenLinks({ vault, vaultDir, path }: { vault: string; vaultDir: string; path: string }) {
  const [err, setErr] = useState<string | null>(null);
  if (!path) return null;
  return (
    <span className="row" style={{ gap: 8 }}>
      <a className="btnlink" href={obsidianUrl(vaultDir, path)} title="用 Obsidian 打开；库名对不上时请用“定位文件”">在 Obsidian 中打开</a>
      <button className="ghost" onClick={() => reveal(vault, path).then(() => setErr(null), (e: Error) => setErr(e.message))}>定位文件</button>
      {err && <small className="err-text">{err}</small>}
    </span>
  );
}

function ProfileCard({ p }: { p: Profile }) {
  const ctx: MdCtx = { vault: p.vault, folder: p.folder };
  return (
    <>
      <div className="card">
        <div className="row" style={{ alignItems: "baseline", gap: 12, flexWrap: "wrap" }}>
          <h2 style={{ margin: 0 }}>{p.company}</h2>
          <span className="muted">{p.code ?? p.folder}</span>
          <span className="pill b">{p.vault}</span>
          <span className="pill b">{p.coverage_level}</span>
          <span className="sp" style={{ marginLeft: "auto" }}><OpenLinks vault={p.vault} vaultDir={p.vault_dir} path={p.path_profile} /></span>
        </div>
        <div className="kpis">
          <div className="kpi"><b><span className={`pill ${ratingClass(p.rating)}`} style={{ fontSize: 16 }}>{p.rating || p.rating_raw || "未评级"}</span></b><span>评级{p.rating_date ? ` · ${p.rating_date}` : ""}{p.rating_legacy && !p.rating ? ` · 旧字段 ${p.rating_legacy}` : ""}</span></div>
          <div className="kpi"><b>{targetText(p)}</b><span>目标价 {p.currency}{p.target_is_range ? "（区间，空间按中值）" : ""}{p.currency_inferred ? "（币种按代码推断）" : ""}</span></div>
          <div className="kpi"><b>{priceText(p.price, p.price_currency)}</b><span>现价{p.price_date ? ` · ${p.price_date}` : ""}{p.price_source ? ` · ${p.price_source}` : ""}</span></div>
          <div className="kpi"><b>{upsideText(p.upside, p.upside_note)}</b><span title={p.upside_note}>{p.upside == null ? p.upside_note || "距目标价" : "距目标价"}</span></div>
          <div className="kpi"><b>{p.last_updated || "-"}</b><span>最后更新 · {fmtDays(p.days_since_update)}</span></div>
          <div className="kpi"><b>{p.n_overdue ? <span className="pill a" style={{ fontSize: 16 }}>{p.n_overdue}</span> : "0"}</b><span>催化剂待核查 / 共 {p.n_catalysts}</span></div>
        </div>
        {p.anchor_note && <p className="note" style={{ margin: 0 }}>{p.anchor_note}，不换算成本页币种去比较。</p>}
        {p.evidence_status && <p className="note" style={{ margin: 0 }}>证据状态：{p.evidence_status}</p>}
        {p.pending.length > 0 && (
          <div className="banner warn">
            <b>待补 {p.pending.length} 项</b>
            <span>{p.pending.map((x) => `${x.item}${x.detail ? `（${x.detail}）` : ""}`).join("；")}</span>
          </div>
        )}
      </div>
      <div className="card onepager">
        {p.sections.map((s, i) => <Sec key={i} s={s} ctx={ctx} overdue={s.key === "catalyst" ? p.n_overdue : 0} />)}
      </div>
    </>
  );
}

const LABEL: Record<string, string> = { scope: "资料范围与日期", intro: "页首" };

function Sec({ s, ctx, overdue }: { s: Section; ctx: MdCtx; overdue: number }) {
  const html = useMemo(() => renderMd(s.md, ctx), [s.md, ctx.vault, ctx.folder]); // eslint-disable-line react-hooks/exhaustive-deps
  const title = s.title || LABEL[s.key] || "";
  return (
    <details open={!COLLAPSED.has(s.key)}>
      <summary>
        <span>{title}</span>
        {overdue > 0 && <span className="pill a">已过期待核查 {overdue}</span>}
      </summary>
      <div className="mdv" dangerouslySetInnerHTML={{ __html: html }} />
    </details>
  );
}

function Timeline({ items }: { items: Change[] }) {
  const [all, setAll] = useState(false);
  if (!items.length) return <div className="card"><h3>边际变化</h3><p className="muted" style={{ margin: 0 }}>没有读到边际变化条目。</p></div>;
  const shown = all ? items : items.slice(0, 12);
  return (
    <div className="card">
      <div className="row"><h3 style={{ margin: 0 }}>边际变化</h3><small className="muted">{items.length} 条，新的在前</small></div>
      <ol className="tl">
        {shown.map((e) => (
          <li key={`${e.vault}/${e.event_id}`}>
            <div className="tlh">
              <b>{e.date || "日期不完整"}</b>
              <span className={`pill ${dirClass(e.direction)}`} title={e.direction_raw}>{dirText(e.direction, e.direction_raw)}</span>
              <span className="tlt">{e.title || ""}</span>
            </div>
            {!e.direction && e.direction_raw && <div className="note">影响方向原文：{e.direction_raw.split("\n")[0]}</div>}
            <dl className="kv2">
              {e.event && <><dt>事件</dt><dd className="mdv" dangerouslySetInnerHTML={{ __html: renderMd(e.event, { vault: e.vault, folder: e.folder }) }} /></>}
              {e.evidence && <><dt>证据</dt><dd className="mdv" dangerouslySetInnerHTML={{ __html: renderMd(e.evidence, { vault: e.vault, folder: e.folder }) }} /></>}
              {e.revision && <><dt>对原有逻辑的修正</dt><dd className="mdv" dangerouslySetInnerHTML={{ __html: renderMd(e.revision, { vault: e.vault, folder: e.folder }) }} /></>}
              {e.followups.length > 0 && <><dt>后续验证点</dt><dd><ul>{e.followups.map((f, i) => <li key={i}>{f}</li>)}</ul></dd></>}
            </dl>
          </li>
        ))}
      </ol>
      {items.length > 12 && <button className="ghost" onClick={() => setAll(!all)}>{all ? "收起" : `展开全部 ${items.length} 条`}</button>}
    </div>
  );
}
