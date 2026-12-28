/* eslint-disable @typescript-eslint/no-explicit-any */
// 看板里不是图的部分：八段罗盘、五部门资金表、行业资金属性、海外传导链、风格四阶段复盘、
// 旧版首页的资金与海外摘要卡；投资体系几块在 SystemPanels.tsx。内容和口径照 A股看板.html（2026-12-28 版）。
import { useContext, useEffect, useState, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { STAGE_KEYS, cssVar, f2, f2s, lastNotNull } from "./charts";
import { GROUP_VAR } from "./chips";
import { GoContext } from "./go";
import type { Legacy } from "./legacy";
import { Card } from "./Summary";
import { Combo, DataStatus, Defense, Direction, FundBehavior, Journal, Monitor, Position, Src, StyleVerdict, Tri } from "./SystemPanels";

const num = (v: number) => (+v).toLocaleString("zh-CN");
const sideVar = (i: number) => (i < 4 ? "--c1" : "--c2");

function Cond({ ok, text, ev }: { ok: boolean | null; text: ReactNode; ev?: ReactNode }) {
  return (
    <li className={ok == null ? "na" : ok ? "yes" : "no"}>
      <b>{ok == null ? "–" : ok ? "✓" : "✗"}</b>{text}{ev && <small className="ev">{ev}</small>}
    </li>
  );
}

const STAGE_POS = [[40, 150], [120, 112], [205, 72], [290, 28], [375, 88], [455, 58], [540, 108], [630, 158]];
const STAGE_PATH = "M8,168 C20,176 28,166 40,150 S95,135 120,112 S180,95 205,72 S262,20 290,28 S350,96 375,88 S430,48 455,58 S515,100 540,108 S600,170 630,158";

/** 条件实测值下面列出用到的数据来源，点一下跳到对应的图。 */
function Sources({ keys, sources }: { keys: string[]; sources: Record<string, any> }) {
  return keys.map((k) => {
    const x = sources[k];
    if (!x) return <span key={k} className="src">数据缺失</span>;
    return (
      <Src key={k} to={x.chart} old={x.stale || x.frozen} title={`${x.prov} · ${x.sheet} · ${x.ind}`} ymode={k === "erp" ? "roll" : undefined}>
        {x.name} · {String(x.prov).replace(/（.*/, "")} · {String(x.date).slice(2)}{x.frozen ? " 停更" : x.stale ? " 过期" : ""}
      </Src>
    );
  });
}

/** 某个来源被哪几段的哪些条件用到。 */
function stageUses(s: any) {
  const u: Record<string, [string, string, boolean | null, string][]> = {};
  STAGE_KEYS.forEach((k) => s.rules[k].forEach((r: any[]) => (r[3] ?? []).forEach((q: string) => {
    (u[q] ??= []).push([k, r[0], r[1], r[2]]);
  })));
  return u;
}

/** 反向联动：被八段引用的图下面列出相关条件现在是否满足。 */
export function StageRefs({ id, k }: { id: string; k: any }) {
  const go = useContext(GoContext);
  const sources: Record<string, any> = k?.stage?.sources ?? {};
  const keys = Object.keys(sources).filter((q) => sources[q].chart === id);
  if (!keys.length) return null;
  const u = stageUses(k.stage);
  return (
    <div className="sref">
      <b>用于八段判定</b>
      {keys.map((q) => (
        <div key={q}>
          <span>{sources[q].name}（{sources[q].date}）</span>
          {(u[q] ?? []).map(([st, text, ok, val]) => (
            <button type="button" key={`${st}-${text}`} className={ok ? "yes" : ""} title={`${text}；当前：${val}`} onClick={() => go("k0", { stage: st })}>
              {ok == null ? "–" : ok ? "✓" : "✗"} {st}
            </button>
          ))}
        </div>
      ))}
    </div>
  );
}

function SourceTable({ s }: { s: any }) {
  const sources: Record<string, any> = s.sources ?? {};
  const u = stageUses(s);
  const keys = Object.keys(sources);
  if (!keys.length) return null;
  return (
    <details className="doc">
      <summary>数据来源一览（{keys.length} 项）</summary>
      <div className="btable free"><table className="kt">
        <thead><tr><th>数据</th><th>来源</th><th>存放位置</th><th>原始指标 / 算法</th><th className="r">判定所用值</th><th>数据日</th><th>用于哪几段</th></tr></thead>
        <tbody>
          {keys.map((q) => {
            const x = sources[q];
            const used = Array.from(new Set((u[q] ?? []).map((a) => a[0])));
            return (
              <tr key={q}>
                <td><Src to={x.chart} ymode={q === "erp" ? "roll" : undefined}>{x.name}</Src></td><td>{x.prov}</td><td>{x.sheet}</td><td className="nt">{x.ind}</td>
                <td className="r">{x.v} {x.unit}</td>
                <td>{x.date} {(x.frozen || x.stale) && <span className="btag red">{x.frozen ? "停更" : "过期"}</span>}</td>
                <td>{used.length === 8 ? "全部八段" : used.join("、")}</td>
              </tr>
            );
          })}
        </tbody>
      </table></div>
    </details>
  );
}

function Stages({ s }: { s: any }) {
  const loc = useLocation();
  const wanted = (loc.state as { stage?: string } | null)?.stage;
  const [sel, setSel] = useState<string>(wanted ?? s.final);
  useEffect(() => { if (wanted) setSel(wanted); }, [wanted, loc.key]);
  const h = s.hit, info = s.info[sel];
  return (
    <div className="kbox">
      <div className="k0head">
        <b>{s.text}</b>
        <span className="btag">{s.manual ? `人工结论 · 引擎为 ${s.engine_text}` : "引擎结论，待你确认"}</span>
        <small>截至 {s.asof} · 最高分与次高分相差 {s.gap} 分</small>
      </div>
      <svg viewBox="0 0 670 190" role="img" aria-label={`牛熊八段路径，当前第 ${s.final} 段`}>
        <path d={STAGE_PATH} fill="none" stroke="var(--line)" strokeWidth="3" />
        <line x1="332" x2="332" y1="8" y2="182" stroke="var(--line)" strokeDasharray="4 4" />
        <text x="10" y="18" className="st">升估值</text>
        <text x="342" y="18" className="st">杀估值</text>
        {STAGE_POS.map(([x, y], i) => {
          const k = STAGE_KEYS[i], on = k === s.final, color = cssVar(sideVar(i));
          return (
            <g key={k} onClick={() => setSel(k)}>
              <circle cx={x} cy={y} r={on ? 19 : 14} fill={on ? color : "var(--panel)"} stroke={color} strokeWidth="2" />
              <text x={x} y={y + 4.5} textAnchor="middle" className="sn" style={{ fill: on ? "#fff" : "var(--ink)" }}>{k}</text>
            </g>
          );
        })}
      </svg>
      <div className="stages">
        {STAGE_KEYS.map((k, i) => {
          const v = s.now[k];
          return (
            <button key={k} className={k === sel ? "on" : ""} onClick={() => setSel(k)}>
              <span>{k} {String(s.info[k][0]).replace(/（.*）/, "")}</span>
              <i><u style={{ width: `${v || 0}%`, background: cssVar(sideVar(i)) }} /></i>
              <em>{v ?? "-"}</em>
            </button>
          );
        })}
      </div>
      <div className="k0det">
        <div><h4>第 {sel} 段 · {info[0]}</h4><p>市场风格：{info[1]}</p><p>策略：{info[2]}</p></div>
        <div>
          <h4>条件核对（{s.now[sel] ?? "-"} 分）</h4>
          <ul className="conds">
            {s.rules[sel].map((r: any[]) => (
              <Cond key={r[0]} ok={r[1]} text={r[0]} ev={r[3] ? <><span>{r[2]}</span> <Sources keys={r[3]} sources={s.sources ?? {}} /></> : undefined} />
            ))}
          </ul>
        </div>
      </div>
      <p className="knote">
        <b>可信度有限：</b>用标注初稿回看 {h.n} 个时点，引擎首选命中 {h.top1}%，前两名包含正确答案 {h.top2}%；永远猜最常见的第 {h.base_stage} 段也有 {h.base}%。
        第 VII 段首选命中 {h.by.VII[0]}/{h.by.VII[1]}。标注本身带有事后判断，因此只作辅助。
      </p>
      <SourceTable s={s} />
    </div>
  );
}

function Depts({ rows }: { rows: any[] }) {
  const span: Record<string, number> = {};
  rows.forEach((r) => { span[r.dept] = (span[r.dept] || 0) + 1; });
  return (
    <div className="btable free"><table className="kt">
      <thead><tr><th>部门</th><th>指标</th><th className="r">最新</th><th className="r">近期变化</th><th className="r">5年分位</th><th>对股市</th><th>数据日</th><th>说明</th></tr></thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={`${r.dept}-${r.name}`}>
            {r.dept !== rows[i - 1]?.dept && <th rowSpan={span[r.dept]}>{r.dept}</th>}
            <td>{r.name}</td>
            <td className="r">{r.v == null ? "-" : `${num(r.v)} ${r.unit}`}</td>
            <td className="r">{r.chg == null ? "-" : (r.chg > 0 ? "+" : "") + num(r.chg)}</td>
            <td className="r">{r.pct == null ? "-" : `${r.pct}%`}</td>
            <td><Tri v={r.flow} up="流入/利好" dn="流出/利空" /></td>
            <td>{r.date || "-"}</td>
            <td className="nt">{r.note}</td>
          </tr>
        ))}
      </tbody>
    </table></div>
  );
}

const FUNDS = ["外资", "ETF", "公募", "保险", "南向"];
function Industries({ data }: { data: Record<string, any> }) {
  const [open, setOpen] = useState<string | null>(null);
  const [by, setBy] = useState<"cap" | "net">("cap");
  const net = (x: any, c: string) => (x.up[c] || 0) - (x.dn[c] || 0);
  const total = (x: any) => FUNDS.reduce((s, c) => s + net(x, c), 0);
  const mc = (k: string): number => data[k].mc ?? -1;
  const top = Math.max(...Object.keys(data).map(mc), 0);
  const names = Object.keys(data).sort((a, b) => (by === "cap" ? mc(b) - mc(a) : total(data[b]) - total(data[a]) || mc(b) - mc(a)));
  const hasPe = names.some((k) => data[k].pe);
  return (
    <div className="btable"><table className="kt">
      <thead><tr>
        <th>申万一级</th><th className="r srt"><button type="button" onClick={() => setBy("cap")}>总市值（万亿）{by === "cap" ? " ↓" : ""}</button></th><th className="r">样本家数</th><th>主导资金（家数）</th>
        {FUNDS.map((c) => <th key={c} className="r">{c}</th>)}
        <th className="r srt"><button type="button" onClick={() => setBy("net")}>边际合计{by === "net" ? " ↓" : ""}</button></th>{hasPe && <th className="r">市盈率（分位）</th>}
      </tr></thead>
      <tbody>
        {names.map((k) => {
          const x = data[k];
          const dom = Object.keys(x.dom).sort((a, b) => x.dom[b] - x.dom[a]).slice(0, 3).map((c) => `${c} ${x.dom[c]}`).join(" · ");
          const rows = [
            <tr key={k} className="ck" onClick={() => setOpen(open === k ? null : k)}>
              <td><button aria-expanded={open === k}>{open === k ? "▾ " : "▸ "}{k}</button></td>
              <td className="r"><i className="wb"><u style={{ width: `${x.mc == null || !top ? 0 : (x.mc / top) * 100}%` }} /></i> {x.mc == null ? "-" : (x.mc / 1e4).toFixed(2)}</td>
              <td className="r">{x.n}</td>
              <td>{dom}</td>
              {FUNDS.map((c) => {
                const u = x.up[c] || 0, n = x.dn[c] || 0;
                return <td key={c} className={`r${u - n >= 3 ? " hot" : u - n <= -3 ? " cool" : ""}`}>{u || n ? `+${u} / −${n}` : "·"}</td>;
              })}
              <td className="r"><b>{total(x) > 0 ? "+" : ""}{total(x)}</b></td>
              {hasPe && <td className="r">{x.pe ? `${x.pe[0]}（${x.pe[1]}%）` : "-"}</td>}
            </tr>,
          ];
          if (open === k) rows.push(
            <tr key={`${k}-list`}><td colSpan={FUNDS.length + 5 + (hasPe ? 1 : 0)} className="lst">
              <table className="kt in">
                <thead><tr><th>个股</th><th className="r">市值(亿)</th><th>主导资金</th><th className="r">占比</th><th>边际资金</th><th className="r">变动</th></tr></thead>
                <tbody>
                  {x.list.map((r: any[], i: number) => (
                    <tr key={i}>
                      <td>{r[0]}</td><td className="r">{r[1] == null ? "-" : num(r[1])}</td><td>{r[2]}</td><td className="r">{f2(r[3])}%</td>
                      <td>{r[4] ? `${r[4]} ${r[5]}` : "无明显变动"}</td><td className="r">{r[4] ? `${f2s(r[6])}pct` : "-"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </td></tr>,
          );
          return rows;
        })}
      </tbody>
    </table></div>
  );
}

function Chain({ o }: { o: any }) {
  return (
    <div className="kbox">
      <div className="chain">
        {o.nodes.map((n: any, i: number) => (
          <div className="node" key={n.name}>
            <small>{i === 7 ? "旁支" : i + 1}</small><b>{n.name}</b>
            <div className="v">{num(n.v)}<i>{n.unit}</i></div>
            <div>3个月 {n.chg > 0 ? "+" : ""}{num(n.chg)}</div>
            <Tri v={n.wind} up="顺风" dn="逆风" />
            <p>{n.desc}（{n.date}）</p>
          </div>
        ))}
      </div>
      <h4>企业重新转向持汇的四个确认信号：{o.verdict}</h4>
      <ul className="conds">{o.signals.map((s: any) => <Cond key={s.name} ok={s.ok} text={s.name} ev={s.ev} />)}</ul>
    </div>
  );
}

function Phases({ r }: { r: any }) {
  const turns = r.labels.filter((x: any) => x.kind === "美元拐点");
  return (
    <>
      <div className="btable free"><table className="kt">
        <thead><tr><th>阶段</th><th>时间</th><th>为什么（PPT 第20页）</th><th>实际领涨行业（进入季度前五的次数）</th></tr></thead>
        <tbody>
          {r.labels.filter((x: any) => x.kind === "阶段").map((x: any) => {
            const count: Record<string, number> = {};
            let n = 0;
            r.quarters.forEach((q: any) => {
              if (q.q >= x.start && q.q <= x.end) { n++; q.top.forEach((t: any) => { count[t[0]] = (count[t[0]] || 0) + 1; }); }
            });
            const top = Object.keys(count).sort((a, b) => count[b] - count[a]).slice(0, 6).map((k) => `${k} ${count[k]}`).join(" · ");
            return (
              <tr key={x.name}>
                <td><b>{x.name}</b></td><td>{x.start.slice(0, 4)}–{(x.end || "").slice(0, 4)}</td><td className="nt">{x.why}</td>
                <td className="nt">{n ? `${top}（共 ${n} 季${x.start < "2015-04" ? "，仅含 2015 年" : ""}）` : "行业季末数据从 2015 年起，无法核对"}</td>
              </tr>
            );
          })}
        </tbody>
      </table></div>
      <p className="knote">美元拐点（东吴证券风格研判理论）：{turns.map((x: any, i: number) => `${"①②③④⑤".charAt(i)} ${x.start.slice(0, 7)} ${x.name}`).join("；")}</p>
    </>
  );
}

export function CustomPanel({ id, d, warnings }: { id: string; d: Legacy; warnings: number }) {
  const K = d.chips, O = d.overseas, R = d.regime, S = d.system;
  if (id === "c0" && S && K) return <Monitor d={d} warnings={warnings} />;
  if (id === "c1" && S) return <Combo d={d} />;
  if (id === "p0" && S) return <Position d={d} />;
  if (id === "p2" && S?.defense) return <Defense d={d} />;
  if (id === "d0" && S) return <Direction d={d} />;
  if (id === "g0" && R) return <FundBehavior r={R} />;
  if (id === "k0" && K) return <Stages s={K.stage} />;
  if (id === "k3" && K) return <Depts rows={K.depts} />;
  if (id === "k11" && O) return <Chain o={O} />;
  if (id === "k13" && K?.nature) return <Industries data={K.nature.industry} />;
  if (id === "k18" && K) return <DataStatus k={K} />;
  if (id === "k19" && K) return <Journal d={d} />;
  if (id === "f0" && R) return <StyleVerdict r={R} />;
  if (id === "f3" && R) return <Phases r={R} />;
  return <div className="muted">这部分没有数据。</div>;
}

/** 主线识别图上方的检验说明和行业大类图例。 */
export function MainlineNote({ r }: { r: any }) {
  const st = r.stat, frac = (a: number[]) => `${a[0]}/${a[1]}`;
  return (
    <>
      <div className="klegend">{Object.keys(GROUP_VAR).filter((g) => g !== "其他").map((g) => <span key={g}><i style={{ background: cssVar(GROUP_VAR[g]) }} />{g}</span>)}</div>
      <div className="knote">
        <b>季度口径的参考：</b>{r.quarters.length} 季里科技主线有 {st.tech[1]} 季，成长跑赢价值 {frac(st.tech)}；其余 {frac(st.notech)}。样本太少，还不能单独证明“有主线就是成长”，所以当前风格以上面的日度指标判定。
      </div>
    </>
  );
}

/** 三因素图上方的当前结论。 */
export function FactorsNote({ k }: { k: any }) {
  const e = k.erp, F = k.factors, h = F.hit;
  const w = (v: number) => (v > 0 ? "好" : v < 0 ? "坏" : "数据不足");
  return (
    <>
      <div className="desc">
        当前 ERP <b>{w(F.now.erp)}</b>、流动性 <b>{w(F.now.liq)}</b>、盈利 <b>{w(F.now.prof)}</b> → {F.verdict}。
        {e.pole && <>ERP 上次触及{e.state > 0 ? "便宜" : "昂贵"}极为 {e.pole}（z={f2s(e.pole_z)}），现在 z={f2s(e.z)}。</>}
        {e.state < 0 && e.z > 0 && "估值本身已不贵，但摆动方向仍是走向便宜，所以记为坏；摆到便宜极后才转为好。"}
      </div>
      <div className="desc sub">与 PPT 第21页区间的一致数：ERP {h.erp.join("/")}，流动性 {h.liq.join("/")}，盈利 {h.prof.join("/")}（只统计引擎有数据的区间）。不一致多因口径不同，例如 2014–2015 年 PPT 依据降息降准判流动性为好，引擎看的是 M1 与社融增速。</div>
    </>
  );
}

/** 旧版首页里“资金与海外”这组摘要卡；八段、三因素、风格已经在总结论里。 */
export function ChipCards({ d }: { d: Legacy }) {
  const go = useContext(GoContext);
  const K = d.chips, O = d.overseas;
  if (!K || !O) return null;
  const up = K.depts.filter((r: any) => r.flow > 0).length, dn = K.depts.filter((r: any) => r.flow < 0).length;
  const margin = K.depts.find((r: any) => r.name === "两融余额");
  const eff = lastNotNull(K.monthly.eff3);
  const node = (n: string) => O.nodes.find((x: any) => x.name === n);
  const carry = node("持汇综合收益"), settle = node("6个月净结汇率");
  return (
    <div className="bgroups">
      <div className="bgroup"><h3>资金与海外</h3><div className="bcards">
        <Card k="五部门资金指标" onGo={() => go("k3")} v={<>{up}<small> 流入</small> {dn}<small> 流出</small></>} s={margin?.chg == null ? "两融数据缺失" : `两融 3 个月 ${num(margin.chg)} 亿`} />
        <Card k="推动效率（3个月）" onGo={() => go("k9")} v={f2s(eff.v)} s={`${eff.i >= 0 ? K.monthly.dates[eff.i].slice(0, 7) : "-"} · 涨跌幅 ÷ 换手率`} />
        {carry && <Card k="持汇综合收益" onGo={() => go("k14")} v={<>{f2s(carry.v)}<small>%</small></>} s={<>{carry.v > 0 ? "倾向持汇" : "倾向结汇"} <Tri v={carry.wind} up="顺风" dn="逆风" /></>} />}
        {settle && <Card k="6个月净结汇率" onGo={() => go("k15")} v={<>{settle.v}<small>%</small></>} s={<>3 个月 {f2s(settle.chg)}pct <Tri v={settle.wind} up="顺风" dn="逆风" /></>} />}
      </div></div>
    </div>
  );
}
