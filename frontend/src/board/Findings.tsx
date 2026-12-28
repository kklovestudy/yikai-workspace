// 看板核心结论：越过参考线的指标按机会、风险、历史极值分三栏，放在看板和首页最前面。
// 判断在后端做（modules/board/findings.py），这里只展示。
import { Link } from "react-router-dom";
import type { Check, Findings } from "../api/board";
import { panelLink } from "./layout";

const SIDES = [
  { key: "opportunity", label: "机会", none: "没有指标进入机会区" },
  { key: "risk", label: "风险", none: "没有指标进入风险区" },
  { key: "extreme", label: "历史极值", none: "没有指标进入历史最高或最低 5%" },
] as const;
const MAX_NAMES = 5;

const jump = (c: Check) => panelLink(c.panel);

function Item({ c }: { c: Check }) {
  const more = c.names.length - MAX_NAMES;
  return (
    <li>
      <Link {...jump(c)} title={`${c.rule}（${c.source}）`}>
        <span className="fv">{c.verdict}</span>
        {c.level === "strong" && c.side !== "extreme" && <span className={`btag ${c.side === "risk" ? "red" : "green"}`}>强</span>}
        {c.new && <span className="btag blue">新</span>}
      </Link>
      {c.names.length > 0 && (
        <div className="fn">
          {c.names.slice(0, MAX_NAMES).map((n) => `${n.name} ${n.value > 0 ? "+" : ""}${n.value.toFixed(1)}`).join("、")}{more > 0 && ` 等 ${c.names.length} 个`}
        </div>
      )}
      {c.pct != null && <div className="pbar" title={`历史分位 ${c.pct}%`}><i style={{ width: `${Math.max(1, Math.min(100, c.pct))}%` }} /></div>}
      <div className="fmeta">
        {c.title} <b>{c.value}</b>
        {c.pct != null && <> · 分位 {c.pct}%（{c.since?.slice(0, 7)} 起）</>}
        {c.streak && !c.new && <> · {c.streak}</>} · {c.date}
      </div>
    </li>
  );
}

function Rules({ f }: { f: Findings }) {
  const rows: [Check, string][] = [
    ...f.triggered.map((c): [Check, string] => [c, SIDES.find((s) => s.key === c.side)?.label ?? ""]),
    ...f.normal.map((c): [Check, string] => [c, "未越线"]),
    ...f.unjudged.map((c): [Check, string] => [c, `没有判断：${c.reason}`]),
  ];
  return (
    <details className="doc">
      <summary>判断规则和全部 {rows.length} 项检查</summary>
      <div className="btable"><table className="lb frules">
        <thead><tr><th>指标</th><th>最新值</th><th>日期</th><th>结果</th><th>规则</th><th>规则来源</th></tr></thead>
        <tbody>
          {rows.map(([c, state]) => (
            <tr key={c.id}><td><Link {...jump(c)}>{c.title}</Link></td><td>{c.value || "-"}</td><td>{c.date ?? "-"}</td><td>{state}</td><td>{c.rule}</td><td>{c.source}</td></tr>
          ))}
        </tbody>
      </table></div>
    </details>
  );
}

/** match：只看某个页签上的图对应的结论；不给就是全部。 */
export function FindingsPanel({ f, error, match, compact }: { f: Findings | null; error: string | null; match?: (c: Check) => boolean; compact?: boolean }) {
  if (error) return <div className="banner err"><b>核心结论没有生成</b><span>{error}</span></div>;
  if (!f) return null;
  const hits = f.triggered.filter((c) => !match || match(c));
  const count = (k: string) => hits.filter((c) => c.side === k).length;
  const unjudged = f.unjudged.filter((c) => !match || match(c)).length;
  return (
    <section className={`findings${compact ? " compact" : ""}`} aria-label="核心结论">
      <div className="fh">
        {!compact && <h2>{match ? "本页核心结论" : "核心结论"}</h2>}
        <span>机会 <b>{count("opportunity")}</b> 条 · 风险 <b>{count("risk")}</b> 条 · 历史极值 <b>{count("extreme")}</b> 条</span>
        {unjudged > 0 && <span className="fw">{unjudged} 项数据过旧或缺失，没有判断</span>}
      </div>
      <div className="fcols">
        {SIDES.map((s) => {
          const items = hits.filter((c) => c.side === s.key);
          return (
            <div key={s.key} className={`fcol ${s.key}`}>
              <h3>{s.label}</h3>
              {items.length ? <ul>{items.map((c) => <Item key={c.id} c={c} />)}</ul> : <p>{s.none}</p>}
            </div>
          );
        })}
      </div>
      {!compact && !match && <Rules f={f} />}
    </section>
  );
}
