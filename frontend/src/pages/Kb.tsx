// 研究知识库（PRD 7）：覆盖公司评级表、催化剂与后续验证点、待补清单、文档库（手工导入的研报纪要）。
// 数据来自 Obsidian 编目（只读公司主页和边际变化），点公司进个股页的“研究”标签看公司档案。
import { useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ApiError } from "../api/client";
import { useTaskAction, useTasks } from "../api/hooks";
import {
  obsidianUrl,
  reveal,
  useKbCatalysts,
  useKbFollowups,
  useKbPending,
  useKbRatings,
  useKbRatingsPb,
  type KbMetaBrief,
  type RatingRow,
} from "../api/kb";
import { barWidth, download, toCsv, type Col } from "../lib/fin";
import { dirClass, dirText, fmtDays, groupByMonth, priceText, ratingClass, sortRatings, targetText, upsideText, type RatingSort } from "../lib/kb";
import { useListCtx } from "../store/listctx";
import { usePeek } from "../store/peek";
import { DocLibrary } from "../components/Docs";
import { PriceDay } from "../components/DataDates";
import { sourceName } from "../lib/provenance";
import { CompanyLink } from "../components/CompanyLink";

const TABS = [
  ["ratings", "评级表"],
  ["catalysts", "催化剂"],
  ["followups", "后续验证点"],
  ["pending", "待补清单"],
  ["docs", "文档库"],
] as const;
type Tab = (typeof TABS)[number][0];

export function Kb() {
  const [sp, setSp] = useSearchParams();
  const tab = (TABS.find(([k]) => k === sp.get("tab"))?.[0] ?? "ratings") as Tab;
  const ratings = useKbRatings();
  const meta = ratings.data?.meta;
  const notScanned = ratings.error instanceof ApiError && ratings.error.status === 404;
  return (
    <div className="fin kb" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="qhead row" style={{ alignItems: "flex-end", gap: 16, flexWrap: "wrap" }}>
        <div>
          <h1 style={{ margin: 0 }}>研究知识库</h1>
          {meta && <MetaLine m={meta} />}
        </div>
        <span style={{ marginLeft: "auto" }}><ScanButtons /></span>
      </div>
      <LastScanNote />
      <div className="tabs">
        {TABS.map(([k, l]) => (
          <button key={k} className={k === tab ? "on" : ""} onClick={() => setSp({ tab: k })}>
            {l}
            {k === "pending" && meta ? <small> {meta.pending_companies}</small> : null}
            {k === "catalysts" && meta?.overdue ? <small> 待核查 {meta.overdue}</small> : null}
          </button>
        ))}
      </div>
      {tab === "docs" ? (
        <DocLibrary initialQ={sp.get("q") ?? ""} />
      ) : notScanned ? (
        <div className="banner info"><span>{(ratings.error as Error).message}</span></div>
      ) : ratings.error ? (
        <div className="banner err"><span>{(ratings.error as Error).message}</span></div>
      ) : (
        <>
          {tab === "ratings" && <Ratings />}
          {tab === "catalysts" && <Catalysts />}
          {tab === "followups" && <Followups />}
          {tab === "pending" && <Pending />}
        </>
      )}
    </div>
  );
}

function MetaLine({ m }: { m: KbMetaBrief }) {
  return (
    <div className="meta">
      <span>扫描于 {m.scanned_at.replace("T", " ").slice(0, 16)}</span>
      {m.vaults.map((v) => (
        <span key={v.lib} title={v.root}>{v.lib}：{v.error ? <b className="err-text">{v.error}</b> : `一页纸 ${v.profiles} · 公司目录 ${v.folders}`}</span>
      ))}
      <span>未更新阈值 {m.settings.stale_days} 天</span>
    </div>
  );
}

function ScanButtons() {
  const { data: tasks } = useTasks();
  const action = useTaskAction();
  const t = tasks?.types.find((x) => x.type === "kb.scan");
  const run = t?.active_run ? tasks?.runs.find((r) => r.id === t.active_run) : undefined;
  const busy = !!run && (run.status === "queued" || run.status === "running");
  const reason = t?.disabled_reason ?? (run ? "上一次扫描还没结束" : null);
  return (
    <span className="row" style={{ gap: 8 }}>
      <button className="pri" disabled={!t || !!reason || action.isPending} title={reason ?? "只重新解析变化过的文件"}
        onClick={() => action.mutate({ kind: "run", task: "kb.scan" })}>
        {busy ? `扫描中 ${Math.round(run!.progress)}%` : "重扫"}
      </button>
      <button disabled={!t || !!reason || action.isPending} title="忽略缓存，全部重新解析"
        onClick={() => action.mutate({ kind: "run", task: "kb.scan", params: { full: "1" } })}>
        全量重扫
      </button>
      {action.error && <span className="err-text">{(action.error as Error).message}</span>}
    </span>
  );
}

function LastScanNote() {
  const { data: tasks } = useTasks();
  const last = tasks?.runs.find((r) => r.task === "kb.scan");
  if (!last) return null;
  if (last.status === "failed") {
    return (
      <div className="banner err">
        <b>上次扫描没有完成</b>
        <span>{last.message}{last.details.length ? `：${last.details.slice(0, 2).join("；")}` : ""}。当前显示的是上一份编目。</span>
        <span className="sp"><Link to="/tasks">看日志 →</Link></span>
      </div>
    );
  }
  return null;
}

// ---------------------------------------------------------------- 评级表
const RATING_CSV: Col[] = [
  { key: "company", label: "公司", fmt: "text" },
  { key: "code", label: "代码", fmt: "text" },
  { key: "vault", label: "库", fmt: "text" },
  { key: "industry", label: "行业", fmt: "text" },
  { key: "coverage_level", label: "覆盖档位", fmt: "text" },
  { key: "rating", label: "评级", fmt: "text" },
  { key: "target_raw", label: "目标价", fmt: "text" },
  { key: "target_adj", label: "除权折算后目标价", fmt: "x" },
  { key: "currency", label: "币种", fmt: "text" },
  { key: "rating_date", label: "评级日期", fmt: "text" },
  { key: "price", label: "现价", fmt: "x" },
  { key: "price_date", label: "现价日期", fmt: "text" },
  { key: "price_source", label: "现价来源", fmt: "text" },
  { key: "upside", label: "距目标价", fmt: "spct" },
  { key: "last_updated", label: "最后更新", fmt: "text" },
  { key: "evidence_status", label: "证据状态", fmt: "text" },
  { key: "latest_change_date", label: "最近边际变化", fmt: "text" },
  { key: "latest_change_direction_raw", label: "影响方向", fmt: "text" },
  { key: "_hits", label: "筛选命中", fmt: "text" },
  { key: "_beat", label: "最新季报", fmt: "text" },
  { key: "_pbpct", label: "PB分位(近5年)", fmt: "pct" },
];

/** 评级与定量信号的背离：给 Buy 但季报不及预期、给 Hold/Sell 但跌进低估区或 PB 低分位。 */
function divergence(r: RatingRow, pbpct: number | null | undefined): string {
  const f = r.fin;
  if (!f) return "";
  if (r.rating === "Buy" && f.beat === "不及预期") return "给了 Buy，但最新季报不及预期";
  const low = f.hits.some((h) => h.view === "low");
  if ((r.rating === "Hold" || r.rating === "Sell") && low) return `给了 ${r.rating}，但已进低估名单`;
  if ((r.rating === "Hold" || r.rating === "Sell") && pbpct != null && pbpct <= 0.1) return `给了 ${r.rating}，但 PB 在近 5 年 ${Math.round(pbpct * 100)}% 分位`;
  if (r.rating === "Sell" && f.beat === "超预期") return "给了 Sell，但最新季报超预期";
  return "";
}

function FinCells({ r, pbpct }: { r: RatingRow; pbpct: number | null | undefined }) {
  const f = r.fin;
  const dv = divergence(r, pbpct);
  const w = barWidth("PB分位", pbpct ?? null);
  return (
    <>
      <td className="l">
        {f?.hits.filter((h) => h.view !== "quarterly").map((h, i) => (
          <Link key={i} to={`/screen?tab=${h.view}`}><span className="pill t" title={h.detail}>{h.label}</span></Link>
        ))}
        {dv && <span className="pill a" title={dv}>背离</span>}
        {!f && <span className="muted">-</span>}
      </td>
      <td title={f?.beat_ratio != null ? `外推/一致预期 ${Math.round(f.beat_ratio * 100)}% · 报告期 ${f.beat_period ?? ""}` : ""}>
        {f?.beat ? <span className={`pill ${f.beat === "超预期" ? "pos" : f.beat === "不及预期" ? "neg" : "b"}`}>{f.beat}</span> : "-"}
      </td>
      <td className={w == null ? "" : "db"} style={w == null ? undefined : { "--w": w } as React.CSSProperties} title={f?.pb != null ? `PB ${f.pb.toFixed(2)}` : ""}>{pbpct != null ? `${Math.round(pbpct * 100)}%` : "-"}</td>
    </>
  );
}

function Ratings() {
  const { data } = useKbRatings();
  const pbq = useKbRatingsPb(!!data);
  const pbOf = (r: RatingRow) => pbq.data?.rows[r.a_code ?? ""]?.pct ?? r.fin?.pbroe_pb_pct ?? null;
  const [onlyDiv, setOnlyDiv] = useState(false);
  const nav = useNavigate();
  const setCtx = useListCtx((s) => s.setCtx);
  const [vault, setVault] = useState("");
  const [ind, setInd] = useState("");
  const [rating, setRating] = useState("");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ key: RatingSort; dir: 1 | -1 }>({ key: "upside", dir: -1 });
  const rows = useMemo(() => data?.rows ?? [], [data]);
  const vaults = useMemo(() => [...new Set(rows.map((r) => r.vault))], [rows]);
  const inds = useMemo(() => [...new Set(rows.map((r) => r.industry).filter(Boolean))].sort(), [rows]);
  const shown = useMemo(() => {
    const f = rows.filter(
      (r) =>
        (!vault || r.vault === vault) &&
        (!ind || r.industry === ind) &&
        (!rating || (rating === "none" ? !r.rating : r.rating === rating)) &&
        (!q || r.company.includes(q) || (r.code ?? "").toUpperCase().startsWith(q.toUpperCase())) &&
        (!onlyDiv || !!divergence(r, pbq.data?.rows[r.a_code ?? ""]?.pct ?? r.fin?.pbroe_pb_pct)),
    );
    return sortRatings(f, sort.key, sort.dir);
  }, [rows, vault, ind, rating, q, sort, onlyDiv, pbq.data]);
  const open = (r: RatingRow) => {
    setCtx({ label: "评级表", path: "/kb?tab=ratings", codes: shown.map((x) => x.code ?? "").filter(Boolean) });
    nav(`/stock/${encodeURIComponent(r.code ?? "")}?tab=res`);
  };
  const th = (key: RatingSort, label: string) => (
    <th className={sort.key === key ? "sorted" : ""} onClick={() => setSort((s) => ({ key, dir: s.key === key ? ((-s.dir) as 1 | -1) : -1 }))}>
      {label}{sort.key === key ? (sort.dir > 0 ? " ↑" : " ↓") : ""}
    </th>
  );
  return (
    <div className="card">
      <div className="fbar">
        <input type="search" placeholder="公司 / 代码" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={vault} onChange={(e) => setVault(e.target.value)}><option value="">全部库</option>{vaults.map((v) => <option key={v}>{v}</option>)}</select>
        <select value={ind} onChange={(e) => setInd(e.target.value)}><option value="">全部行业</option>{inds.map((v) => <option key={v}>{v}</option>)}</select>
        <select value={rating} onChange={(e) => setRating(e.target.value)}>
          <option value="">全部评级</option><option>Buy</option><option>Hold</option><option>Sell</option><option value="none">未评级</option>
        </select>
        {data?.fin_ready && <label className="note"><input type="checkbox" checked={onlyDiv} onChange={(e) => setOnlyDiv(e.target.checked)} /> 只看评级与定量背离</label>}
        <span className="sp note">共 {shown.length} 家</span>
        <button onClick={() => download("覆盖公司评级表.csv", toCsv(shown.map((r) => ({ ...r, _hits: r.fin?.hits.map((h) => h.label).join("、") ?? "", _beat: r.fin?.beat ?? "", _pbpct: pbOf(r) })) as never, RATING_CSV))}>导出 CSV</button>
      </div>
      <p className="note" style={{ margin: 0 }}>
        现价：取行情取数的最新收盘（A 股、港股都有{data?.price_date ? `，最新 ${data.price_date}` : ""}），行情里没有的 A 股退回财务数据库快照；现价旁边是它的日期，橙色表示比表里最新的旧；鼠标停上去看来源。{data?.price_reason ? ` ${data.price_reason}` : ""}
        空间 = 目标价 ÷ 现价 − 1，只在币种相同时计算，区间目标价按中值。
        {data?.fin_ready ? " 筛选命中、最新季报来自财务筛选结果（A+H 按 A 股）；PB 分位为近 5 年历史分位（财务数据库），没有时用 PB-ROE 当期分位。“背离”= 给 Buy 但季报不及预期，或给 Hold/Sell 但进了低估名单、PB 在 10% 分位以下。" : " 读取财务结果后，这里会带出筛选命中、最新季报和 PB 分位。"}
        {pbq.data && !pbq.data.ok && pbq.data.reason ? ` PB 分位：${pbq.data.reason}。` : ""}
      </p>
      <div className="tw tall">
        <table className="ft">
          <thead>
            <tr>
              {th("company", "公司")}
              <th className="l nos">库 · 行业</th>
              <th className="nos">评级</th>
              <th className="nos">目标价</th>
              {th("rating_date", "评级日期")}
              <th className="nos">现价</th>
              {th("upside", "距目标价")}
              <th className="l nos">筛选命中</th>
              <th className="nos">最新季报</th>
              <th className="nos" title="近 5 年 PB 历史分位">PB分位</th>
              {th("last_updated", "最后更新")}
              <th className="l nos">最近边际变化</th>
              <th className="l nos">证据状态</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => (
              <tr key={`${r.vault}/${r.folder}`} className={r.code ? "go" : ""} title={r.code ? "点一下看快览" : undefined}
                onClick={(e) => { if (r.code && !(e.target as HTMLElement).closest("a")) usePeek.getState().setDrawer(r.code); }}>
                <td>{r.code ? <a onClick={() => open(r)}>{r.company}</a> : r.company}<small>{r.code}</small>{!r.matched && <small title="不在标的主数据里">未关联</small>}</td>
                <td className="l"><small style={{ margin: 0 }}>{r.vault}</small> · {r.industry}</td>
                <td><span className={`pill ${ratingClass(r.rating)}`}>{r.rating || r.rating_raw || "未评级"}</span></td>
                <td>{r.target_raw ? `${targetText(r)} ${r.currency}` : "-"}</td>
                <td>{r.rating_date || "-"}</td>
                <td title={r.price_date ? `${r.price_date} · ${sourceName(r.price_source)}` : r.upside_note}>{priceText(r.price, r.price_currency)}<PriceDay date={r.price_date} latest={data?.price_date} /></td>
                <td title={r.upside_note}>{upsideText(r.upside, r.upside_note)}</td>
                <FinCells r={r} pbpct={pbOf(r)} />
                <td title={fmtDays(r.days_since_update)} className={r.days_since_update != null && data && r.days_since_update > data.meta.settings.stale_days ? "warnc" : ""}>
                  {r.last_updated || "-"}
                </td>
                <td className="l">
                  {r.latest_change_date ? (
                    <>
                      {r.latest_change_date} <span className={`pill ${dirClass(r.latest_change_direction)}`} title={r.latest_change_direction_raw}>{dirText(r.latest_change_direction, r.latest_change_direction_raw)}</span>
                    </>
                  ) : <span className="muted">-</span>}
                </td>
                <td className="l ev" title={r.evidence_status}>{r.evidence_status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- 原文链接
/** 催化剂、验证点一键跳到原文（公司主页 / 边际变化），工作台本身不写回 Obsidian。 */
function SourceLinks({ vault, vaultDir, path }: { vault: string; vaultDir?: string; path: string }) {
  const [err, setErr] = useState<string | null>(null);
  if (!path) return null;
  return (
    <span className="row" style={{ gap: 4 }}>
      {vaultDir && <a className="btnlink" href={obsidianUrl(vaultDir, path)} title={`在 Obsidian 中打开 ${path}`}>原文</a>}
      <button className="ghost" title="在资源管理器里定位文件" onClick={() => reveal(vault, path).then(() => setErr(null), (e: Error) => setErr(e.message))}>定位</button>
      {err && <small className="err-text">{err}</small>}
    </span>
  );
}

// ---------------------------------------------------------------- 催化剂
function Catalysts() {
  const { data, error } = useKbCatalysts();
  const [onlyOverdue, setOnlyOverdue] = useState(false);
  const [past, setPast] = useState(false);
  if (error) return <div className="banner err"><span>{(error as Error).message}</span></div>;
  const today = new Date().toISOString().slice(0, 10);
  const overdue = (data?.rows ?? []).filter((r) => r.overdue);
  const rows = onlyOverdue ? [] : (data?.rows ?? []).filter((r) => !r.overdue && (past || !r.due || r.due >= today));
  return (
    <>
    {overdue.length > 0 && (
      <div className="card overdue">
        <div className="ch"><h3>已过期，待核查 {overdue.length} 条</h3><small>核完到 Obsidian 公司主页里更新状态，再重扫</small></div>
        <div className="items">
          {overdue.map((r, i) => (
            <div key={i}>
              <div className="row"><CompanyLink code={r.code}><b>{r.company}</b></CompanyLink><span className="pill a">{r.date_raw}</span><span style={{ marginLeft: "auto" }}><SourceLinks vault={r.vault} vaultDir={r.vault_dir} path={r.path} /></span></div>
              <span>{r.event}</span>
              <small>{[r.type, r.status].filter(Boolean).join("，")}</small>
            </div>
          ))}
        </div>
      </div>
    )}
    <div className="card">
      <div className="fbar">
        <label><input type="checkbox" checked={onlyOverdue} onChange={(e) => setOnlyOverdue(e.target.checked)} /> 只看已过期待核查</label>
        <label><input type="checkbox" checked={past} onChange={(e) => setPast(e.target.checked)} /> 显示已有结果的过去事件</label>
        <span className="sp note">{overdue.length + rows.length} 条</span>
      </div>
      <p className="note" style={{ margin: 0 }}>来自各公司一页纸“催化剂与预期跟踪”节的催化剂表。日期是自由文本，按文中最先出现的日期写法定截止月（2026H2、2026 年内都算到 12 月）；过了截止日、验证状态里仍有“待 / 未”字样，或状态自己写了“过期”的，标为待核查。</p>
      {groupByMonth(rows).map(([m, items]) => (
        <div key={m}>
          <h4 className="mh">{m}</h4>
          <div style={{ overflowX: "auto" }}>
          <table className="ft">
            <tbody>
              {items.map((r, i) => (
                <tr key={i}>
                  <td style={{ width: "9em" }}><CompanyLink code={r.code}>{r.company}</CompanyLink></td>
                  <td className="l wrap">{r.event}</td>
                  <td className="l wrap" style={{ width: "14em" }}>{r.date_raw}</td>
                  <td className="l" style={{ width: "7em" }}>{r.type}</td>
                  <td className="l wrap">{r.status}</td>
                  <td className="nos"><SourceLinks vault={r.vault} vaultDir={r.vault_dir} path={r.path} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </div>
      ))}
    </div>
    </>
  );
}

// ---------------------------------------------------------------- 后续验证点
function Followups() {
  const { data, error } = useKbFollowups();
  const [q, setQ] = useState("");
  if (error) return <div className="banner err"><span>{(error as Error).message}</span></div>;
  const rows = (data?.rows ?? []).filter((r) => !q || r.company.includes(q) || r.point.includes(q));
  return (
    <div className="card">
      <div className="fbar">
        <input type="search" placeholder="公司 / 关键词" value={q} onChange={(e) => setQ(e.target.value)} />
        <span className="sp note">{rows.length} 条</span>
      </div>
      <p className="note" style={{ margin: 0 }}>来自边际变化每条的“后续验证点”，自由文本，没有日期和状态，按所在条目的日期倒序，不判过期。</p>
      <div className="tw">
        <table className="ft">
          <thead><tr><th className="nos">公司</th><th className="nos">条目日期</th><th className="l nos">验证点</th><th className="l nos">所在条目</th><th className="nos">原文</th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td><CompanyLink code={r.code}>{r.company}</CompanyLink></td>
                <td>{r.date || "-"}</td>
                <td className="l wrap">{r.point}</td>
                <td className="l muted wrap">{r.title}</td>
                <td className="nos"><SourceLinks vault={r.vault} vaultDir={r.vault_dir} path={r.path} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- 待补清单
function Pending() {
  const { data, error } = useKbPending();
  const [group, setGroup] = useState("");
  if (error) return <div className="banner err"><span>{(error as Error).message}</span></div>;
  const rows = data?.rows ?? [];
  const groups = [...new Set(rows.map((r) => r.group))];
  const shown = rows.filter((r) => !group || r.group === group);
  const byCompany = new Map<string, typeof rows>();
  for (const r of shown) {
    const k = `${r.vault}/${r.folder}`;
    if (!byCompany.has(k)) byCompany.set(k, []);
    byCompany.get(k)!.push(r);
  }
  const l2 = (data?.no_profile ?? []).filter((v) => v.folders.length);
  const skipped = (data?.skipped ?? []).filter((v) => v.folders.length);
  return (
    <div className="card">
      <div className="fbar">
        <select value={group} onChange={(e) => setGroup(e.target.value)}>
          <option value="">全部分组</option>
          {groups.map((g) => <option key={g}>{g}</option>)}
        </select>
        <span className="sp note">{byCompany.size} 家 · {shown.length} 项</span>
      </div>
      <p className="note" style={{ margin: 0 }}>
        只看 L1 公司（没写覆盖档位的按 L1）。工作台不改库里的文件，请到 Obsidian 里补；补完点“重扫”。
        有边际变化但没有公司主页的目录单独归入“待确认（缺主页）”。
      </p>
      <div className="tw">
        <table className="ft">
          <thead><tr><th className="nos">公司</th><th className="l nos">库</th><th className="l nos">分组</th><th className="l nos">缺什么</th></tr></thead>
          <tbody>
            {[...byCompany.entries()].map(([k, items]) => (
              <tr key={k}>
                <td>{items[0].code ? <Link to={`/stock/${encodeURIComponent(items[0].code)}?tab=res`}>{items[0].company || items[0].folder}</Link> : items[0].folder}<small>{items[0].code}</small></td>
                <td className="l">{items[0].vault}</td>
                <td className="l">{items[0].group}</td>
                <td className="l wrap">
                  {items.map((x, i) => <div key={i}><b>{x.item}</b>{x.detail ? <span className="muted">：{x.detail}</span> : null}</div>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {l2.length > 0 && (
        <details>
          <summary className="note">没有公司主页、也没有边际变化的公司目录（按规范是 L2 / L3，不报待补）：{l2.reduce((n, v) => n + v.folders.length, 0)} 个</summary>
          {l2.map((v) => <p key={v.lib} className="note"><b>{v.lib}</b>：{v.folders.join("、")}</p>)}
        </details>
      )}
      {skipped.length > 0 && (
        <p className="note" style={{ margin: 0 }}>
          已跳过（第一层目录名不是“公司名_代码”，也不在排除清单里）：{skipped.map((v) => `${v.lib}：${v.folders.join("、")}`).join("；")}
        </p>
      )}
    </div>
  );
}
