// 首页每日驾驶舱（PRD 8“今天要看什么”）：大势温度计、L1 空间榜与评级偏离、近 14 天催化剂与待核查、
// 近 7 天边际变化流、数据过期横幅。运行信息、数据源状态、应用可用级别在数据中心。
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useBoardIndex } from "../api/board";
import { PriceDay } from "../components/DataDates";
import { sourceName } from "../lib/provenance";
import { useBrief, type Brief, type BriefCatalyst, type CoverageRow, type Freshness } from "../api/home";
import { useSystemStatus } from "../api/hooks";
import { CoreTrack } from "../components/CoreTrack";
import { obsidianUrl } from "../api/kb";
import { dirClass, dirText, priceText, ratingClass, targetText, upsideText } from "../lib/kb";
import { useListCtx } from "../store/listctx";
import { usePeek } from "../store/peek";
import { FindingsPanel } from "../board/Findings";
import { SummaryCards, Thermo } from "../board/Summary";
import { CompanyLink } from "../components/CompanyLink";

export function Home() {
  const { data: s } = useSystemStatus();
  const { data: board } = useBoardIndex();
  const brief = useBrief();
  const sig = board?.signals;
  const asof = board?.pages[0]?.data_date;
  const boardApp = s?.apps.find((a) => a.id === "board");
  const b = brief.data;
  return (
    <>
      <div className="ph">
        <div>
          <h1>今天要看什么</h1>
          <div className="meta" style={{ marginTop: 6 }}>
            {b && <span>{b.today}</span>}
            {asof ? <span>看板数据截至 {asof}</span> : <span>看板还没有生成</span>}
            {b?.coverage?.price_date && <span>现价截至 {b.coverage.price_date}</span>}
          </div>
        </div>
        {b && <FreshPill items={b.freshness} />}
      </div>
      {s && !s.workspace && <div className="banner warn"><span>还没有打开工作区，请先完成首次启动向导。</span></div>}
      {brief.error && <div className="banner err"><span>{(brief.error as Error).message}</span></div>}
      {b && <StaleBanner items={b.freshness} />}
      <div className="bento">
      <div>
      <div className="card">
        <div className="ch">
          <h3>市场温度和核心结论</h3>
          <Link to="/board" style={{ fontSize: 13 }}>A股看板 →</Link>
        </div>
        {sig ? (
          <>
            <Thermo c={sig} />
            <FindingsPanel f={board.findings} error={board.findings_error} compact />
          </>
        ) : (
          <p className="muted" style={{ margin: 0 }}>
            {boardApp?.level === "full" ? "还没有生成看板，到 A股看板页点“生成看板”。" : "本机没有登记看板取数表，到数据中心登记后生成看板。"}
          </p>
        )}
      </div>
      {s?.workspace && <CoreTrack />}
      {b && !b.kb_reason && <SpaceBoard b={b} />}
      </div>
      <div>
      {b && b.kb_reason && (
        <div className="banner info"><span>研究知识库：{b.kb_reason}</span><span className="sp"><Link to="/kb">去研究知识库 →</Link></span></div>
      )}
      {b && !b.kb_reason && (
        <>
          <CatalystCard b={b} />
          <ChangeFeed b={b} />
        </>
      )}
      </div>
      {sig && <div className="card wide"><h3>看板指标</h3><SummaryCards c={sig} link={false} /></div>}
      </div>
    </>
  );
}

// ---------------------------------------------------------------- 过期横幅
function StaleBanner({ items }: { items: Freshness[] }) {
  const bad = items.filter((x) => x.status !== "ok" && x.level === "warn");
  if (!bad.length) return null;
  return (
    <div className="banner warn" style={{ flexDirection: "column", alignItems: "flex-start", gap: 4 }}>
      <b>{bad.length} 项数据过期，下面的结论可能不是最新</b>
      {bad.map((x) => (
        <span key={x.key}><Link to={x.link}>{x.label}</Link>：{x.note}</span>
      ))}
    </div>
  );
}

/** 都新鲜时只占一枚胶囊，点开看每项数据的日期。 */
function FreshPill({ items }: { items: Freshness[] }) {
  const late = items.filter((x) => x.status !== "ok");
  if (!items.length) return null;
  return (
    <details className="freshbox">
      <summary className={`fresh ${late.length ? "w" : ""}`}>{late.length ? `${late.length} 项数据不是最新` : "数据已同步 ✓"}</summary>
      <div>
        {items.map((x) => (
          <span key={x.key} title={x.expected ? `应有 ${x.expected}` : undefined}>
            <span className={`dot ${x.status === "ok" ? "ok" : "w"}`} /><Link to={x.link}>{x.label}</Link><b>{x.latest ?? "-"}</b>
            {x.status !== "ok" && <small>{x.note}</small>}
          </span>
        ))}
      </div>
    </details>
  );
}

// ---------------------------------------------------------------- 空间榜
type SpaceTab = "buy" | "near" | "dev";

function SpaceBoard({ b }: { b: Brief }) {
  const cov = b.coverage!;
  const [tab, setTab] = useState<SpaceTab>("buy");
  const nav = useNavigate();
  const setCtx = useListCtx((x) => x.setCtx);
  const lists = useMemo(() => {
    const rows = cov.rows.filter((r) => r.code);
    const by = (f: (r: CoverageRow) => boolean, k: (r: CoverageRow) => number) => rows.filter(f).sort((x, y) => k(x) - k(y));
    return {
      buy: by((r) => r.rating === "Buy" && r.upside != null, (r) => -(r.upside ?? 0)),
      near: by((r) => r.near_target, (r) => r.upside ?? 0),
      dev: by((r) => !!r.deviation, (r) => -Math.abs(r.upside ?? 0)),
    };
  }, [cov.rows]);
  const shown = lists[tab];
  const pct = (v: number) => `${v > 0 ? "+" : ""}${Math.round(v * 100)}%`;
  const open = (r: CoverageRow) => {
    setCtx({ label: "首页 · 空间榜", path: "/", codes: shown.map((x) => x.code ?? "").filter(Boolean) });
    nav(`/stock/${encodeURIComponent(r.code ?? "")}`);
  };
  return (
    <div className="card fin kb">
      <div className="ch">
        <h3>{cov.levels.join("/")} 核心覆盖 · 空间榜</h3>
        <div className="seg">
          <button className={tab === "buy" ? "on" : ""} onClick={() => setTab("buy")}>Buy 空间 {lists.buy.length}</button>
          <button className={tab === "near" ? "on" : ""} onClick={() => setTab("near")}>接近/超过目标价 {lists.near.length}</button>
          <button className={tab === "dev" ? "on" : ""} onClick={() => setTab("dev")}>评级与空间背离 {lists.dev.length}</button>
        </div>
        <Link to="/kb?tab=ratings" style={{ fontSize: 13 }}>评级表 →</Link>
      </div>
      <p className="note" style={{ margin: 0 }}>
        统一投资语言：空间 ≥ {pct(cov.buy_min)} 对应 Buy，&lt; {pct(cov.sell_max)} 对应 Sell，其余 Hold；只做提示，不改你的评级。空间 = 目标价 ÷ 最新收盘 − 1（币种相同才算，区间按中值）。
      </p>
      {shown.length === 0 ? (
        <small className="muted">{tab === "buy" ? "没有算得出空间的 Buy 标的（缺现价或目标价）。" : tab === "near" ? "没有接近目标价的标的。" : "评级和当前空间都一致。"}</small>
      ) : (
        <div className="tw" style={{ maxHeight: 360 }}>
          <table className="ft">
            <thead>
              <tr><th className="l nos">公司</th><th className="nos">评级</th><th className="nos">目标价</th><th className="nos">现价</th><th className="nos">现价日期</th><th className="nos">距目标价</th><th className="l nos">{tab === "dev" ? "提示" : "最近边际变化"}</th></tr>
            </thead>
            <tbody>
              {shown.slice(0, 15).map((r) => (
                <tr key={`${r.vault}/${r.code ?? r.company}`} className={r.code ? "go" : ""} title={r.code ? "点一下看快览" : undefined} onClick={() => usePeek.getState().setDrawer(r.code ?? null)}>
                  <td className="l">{r.code ? <a onClick={(e) => { e.stopPropagation(); open(r); }}>{r.company}</a> : r.company}<small>{r.code}</small></td>
                  <td><span className={`pill ${ratingClass(r.rating)}`}>{r.rating || r.rating_raw || "未评级"}</span></td>
                  <td>{r.target_raw ? `${targetText(r)} ${r.currency}` : "-"}</td>
                  <td title={r.price_date ?? ""}>{priceText(r.price, r.price_currency)}</td>
                  <td title={r.price_date ? sourceName(r.price_source) : ""}><PriceDay date={r.price_date} latest={cov.price_date} /></td>
                  <td title={r.upside_note || undefined} className={r.upside == null ? "" : r.upside >= cov.buy_min ? "up" : r.upside < cov.sell_max ? "dn" : ""}>{upsideText(r.upside, r.upside_note)}</td>
                  <td className="l">
                    {tab === "dev" ? <small>{r.deviation}</small> : r.latest_change_date ? (
                      <>{r.latest_change_date} <span className={`pill ${dirClass(r.latest_change_direction)}`}>{dirText(r.latest_change_direction, "")}</span></>
                    ) : <span className="muted">-</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- 催化剂
function CatRow({ c }: { c: BriefCatalyst }) {
  return (
    <div>
      <span style={{ minWidth: "6em" }}><CompanyLink code={c.code}>{c.company}</CompanyLink></span>
      <span style={{ flex: 1 }}>
        {c.overdue && <span className="pill a">待核查</span>} {c.event}
        <small className="muted"> · {c.date_raw}{c.status ? ` · ${c.status}` : ""}</small>
      </span>
      {c.vault_dir && c.path && <a className="btnlink" href={obsidianUrl(c.vault_dir, c.path)} title="在 Obsidian 中打开公司主页">原文</a>}
    </div>
  );
}

function CatalystCard({ b }: { b: Brief }) {
  const c = b.catalysts!;
  return (
    <div className="card kb">
      <div className="ch">
        <h3>催化剂 · 近 {c.days} 天</h3>
        <Link to="/kb?tab=catalysts" style={{ fontSize: 13 }}>催化剂日历 →</Link>
      </div>
      <div className="list">
        {c.overdue.map((x, i) => <CatRow key={`o${i}`} c={x} />)}
        {c.upcoming.map((x, i) => <CatRow key={`u${i}`} c={x} />)}
        {!c.overdue.length && !c.upcoming.length && <div className="muted">近 {c.days} 天没有日期明确的催化剂，也没有逾期待核查的。</div>}
      </div>
      {(c.broad?.length ?? 0) > 0 && (
        <details>
          <summary><small className="muted">另有 {c.broad!.length} 条日期宽泛（如“2026H2”“2027年”）、区间覆盖今天的催化剂</small></summary>
          <div className="list">{c.broad!.map((x, i) => <CatRow key={`b${i}`} c={x} />)}</div>
        </details>
      )}
      {c.overdue.length > 0 && <small className="muted">“待核查”是过了截止日、验证状态仍是“待 / 未”的；核完到 Obsidian 公司主页里更新状态后重扫。</small>}
    </div>
  );
}

// ---------------------------------------------------------------- 边际变化流
function ChangeFeed({ b }: { b: Brief }) {
  const ch = b.changes!;
  const n = (d: string) => ch.rows.filter((r) => r.direction === d).length;
  return (
    <div className="card kb">
      <div className="ch">
        <h3>边际变化 · 近 {ch.days} 天</h3>
        <small>正面 {n("正面")} · 负面 {n("负面")} · 共 {ch.rows.length}</small>
      </div>
      <div className="list">
        {ch.rows.map((r, i) => (
          <div key={i}>
            <span className={`pill ${dirClass(r.direction)}`} title={r.direction_raw}>{dirText(r.direction, r.direction_raw)}</span>
            <span style={{ minWidth: "6em" }}><CompanyLink code={r.code}>{r.company}</CompanyLink></span>
            <span style={{ flex: 1 }}>{r.title || <span className="muted">（无标题）</span>}</span>
            <small className="muted">{r.date.slice(5)}</small>
          </div>
        ))}
        {!ch.rows.length && <div className="muted">{ch.since} 以来三库都没有新的边际变化。</div>}
      </div>
    </div>
  );
}
