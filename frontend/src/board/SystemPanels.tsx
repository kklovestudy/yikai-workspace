/* eslint-disable @typescript-eslint/no-explicit-any */
// 投资体系的几块内容：总结论监控表、仓位、方向、风格、资金行为、数据状态、判断记录。
// 版式和文字照 A股看板.html（2026-12-28 版）的 renderC0、renderP0 等；数值全部由 engine.py 算好，这里只展示。
import { useContext, type ReactNode } from "react";
import { STAGE_KEYS, f2, f2s } from "./charts";
import { GoContext } from "./go";
import type { Legacy } from "./legacy";

const num = (v: number) => (+v).toLocaleString("zh-CN");
const lampClass = (v: number) => `lamp${v > 0 ? " p" : v < 0 ? " n" : ""}`;

export function Src({ to, children, old, title, ymode }: { to: string; children: ReactNode; old?: boolean; title?: string; ymode?: string }) {
  const go = useContext(GoContext);
  return <button type="button" className={`src${old ? " old" : ""}`} title={title} onClick={() => go(to, ymode ? { ymode } : undefined)}>{children} ↗</button>;
}
export function Tri({ v, up, dn, mid }: { v: number | null | undefined; up: string; dn: string; mid?: string }) {
  if (v == null) return <span className="btag">暂缺</span>;
  return v > 0 ? <span className="btag red">{up}</span> : v < 0 ? <span className="btag blue">{dn}</span> : <span className="btag">{mid ?? "中性"}</span>;
}
const Bar = ({ w }: { w: number }) => <i className="wb"><u style={{ width: `${w}%` }} /></i>;
const pctText = (v: number | null) => (v == null ? "-" : `${v}%`);
const signPct = (v: number | null) => (v == null ? "-" : `${f2s(v)}%`);

/** 历史成绩单：某个状态出现后万得全A 的表现，当前所在的那一行标出来。 */
function ScoreTable({ rows, cur, head }: { rows: any[]; cur: string; head: string }) {
  return (
    <div className="btable free"><table className="kt sc">
      <thead><tr><th>{head}</th><th className="r">半年后上涨</th><th className="r">半年中位</th><th className="r">一年后上涨</th><th className="r">一年中位</th><th className="r">一年内最深跌幅</th><th className="r">独立次数</th></tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.k} className={r.k === cur ? "cur" : ""}>
            <td>{r.k} {r.k === cur && <span className="btag red">现在</span>}</td>
            <td className="r">{pctText(r.hw)}</td><td className="r">{signPct(r.hm)}</td>
            <td className="r"><Bar w={r.win || 0} /> {pctText(r.win)}</td>
            <td className="r">{signPct(r.med)}</td><td className="r">{pctText(r.dd)}</td><td className="r">{r.ep ?? "-"}</td>
          </tr>
        ))}
      </tbody>
    </table></div>
  );
}
const curBand = (P: any) => `${P.lo}–${P.hi}%`;
const dirKey = (D: any) => (({ 3: "3 个好", 2: "2 个好", 1: "1 个好（两项不利）", 0: "0 个好（三项不利）" }) as Record<number, string>)[D.good];

function Spark({ v }: { v: number[] }) {
  if (!v || v.length < 3) return null;
  const lo = Math.min(...v), hi = Math.max(...v), n = v.length - 1;
  const X = (i: number) => (2 + (i / n) * 92).toFixed(1);
  const Y = (y: number) => (hi > lo ? 15 - ((y - lo) / (hi - lo)) * 12 : 9).toFixed(1);
  return (
    <svg viewBox="0 0 98 18" preserveAspectRatio="none" aria-hidden="true">
      <polyline fill="none" stroke="var(--soft)" strokeWidth="1.2" vectorEffect="non-scaling-stroke" points={v.map((y, i) => `${X(i)},${Y(y)}`).join(" ")} />
      <circle cx={X(n)} cy={Y(v[n])} r="1.9" fill="var(--teal)" />
    </svg>
  );
}

/** 打印总结论：只留监控表这一块，按 A4 横向、浅色打一页；打完恢复原样。 */
function printSummary() {
  const target = document.getElementById("c0");
  if (!target) return;
  const root = document.documentElement;
  const theme = root.dataset.theme;
  const path: Element[] = [];
  for (let p: Element | null = target; p && p !== document.body; p = p.parentElement) path.push(p);
  const page = document.createElement("style");
  page.textContent = "@page { size: A4 landscape; margin: 8mm; }";
  const done = () => {
    path.forEach((p) => p.classList.remove("print-path"));
    document.body.classList.remove("print-one");
    page.remove();
    if (theme === undefined) delete root.dataset.theme;
    else root.dataset.theme = theme;
    window.removeEventListener("afterprint", done);
  };
  path.forEach((p) => p.classList.add("print-path"));
  document.body.classList.add("print-one");
  document.head.appendChild(page);
  root.dataset.theme = "light";
  window.addEventListener("afterprint", done);
  window.print();
}

/** 总结论：一页 A4 监控表，层次 → 指标 → 定位 → 状态。 */
export function Monitor({ d, warnings }: { d: Legacy; warnings: number }) {
  const go = useContext(GoContext);
  const s = d.system, P = s.position, D = s.direction, st = d.chips.stage, R = d.regime;
  const now = s.combo.card.find((r: any) => r.k === s.combo.now);
  const row = (L: any[], k: string) => L.find((r) => r.k === k) ?? {};
  const pc = row(P.card, curBand(P)), dc = row(D.card, dirKey(D));
  const okn = st.rules[st.final].filter((r: any[]) => r[1]).length;
  const lay: Record<string, [string, string, string, string, string, string]> = {
    pos: ["① 仓位", "现在贵不贵？", s.run + (s.guard ? "，极度防御" : ""), `估值对应 ${P.lo}–${P.hi}%（${P.score} 分）`, s.guard ? "已到下限，只持有防御名单" : `产品下限 ${s.floor}%；同档一年后 ${pc.win}% 上涨`, "p0"],
    dir: ["① 方向", "未来一年涨还是跌？", D.verdict, `${D.good} 项利好，${D.bad} 项不利`, `历史同类一年后 ${dc.win}% 上涨`, "d0"],
    stage: ["② 牛熊八段", "走到哪一步？", `第 ${st.final} 段`, st.info[st.final][0].replace("（", " ").replace("）", ""), `条件满足 ${okn}/${st.rules[st.final].length}；${st.manual ? "人工结论" : "待你确认"}`, "k0"],
    style: ["③ 风格", "买成长还是价值？", R ? R.style : "-", R ? `定价权在${R.pricer}：${R.why}` : "", R?.manual ? "人工结论" : "待你确认", "f0"],
  };
  const df = s.defense;
  const strip: Record<string, ReactNode> = {
    stage: (
      <div className="bar8"><span className="t">八段得分</span>
        {STAGE_KEYS.map((k) => <span key={k} className={k === st.final ? "on" : ""}>{k} {st.now[k] ?? "-"}</span>)}
      </div>
    ),
    style: R && (
      <div className="bar8"><span className="t px">定价权：{R.pricer}</span>
        {R.funds.map((f: any) => <span key={f.name} className={R.pricer.includes(f.name) ? "own" : ""}><i className={lampClass(f.flow)} />{f.name}{f.flow > 0 ? " 加仓" : f.flow < 0 ? " 减仓" : " 平稳"}</span>)}
      </div>
    ),
  };
  const frozen = (d.chips.status ?? []).filter((x: any) => x.state === "frozen" || x.state === "none").length;
  return (
    <div className="a4wrap">
      <div className="a4">
        <div className="hd"><b>A股投资体系监控表</b><span>估值定仓位 → 三因素定方向 → 八段定节奏 → 资金定风格</span><span>数据截至 {d.summary?.asof ?? d.chips.asof}</span>
          <button type="button" className="ghost noprint" onClick={printSummary}>打印总结论</button></div>
        <div className="say"><b>{s.head}</b><span>{s.act}。{now?.ep ? `同样的组合历史上出现过 ${now.ep} 次：半年后中位 ${f2s(now.hm)}%，一年后 ${f2s(now.med)}%。` : ""}</span></div>
        <table className="c0">
          <colgroup><col style={{ width: 170 }} /><col style={{ width: 138 }} /><col className="hm" style={{ width: 106 }} /><col style={{ width: 138 }} /><col className="hm" style={{ width: 62 }} /><col className="hm" style={{ width: 84 }} /><col style={{ width: 82 }} /><col className="hm" /><col className="hm" style={{ width: 62 }} /></colgroup>
          <thead><tr><th>层次与结论</th><th>指标</th><th className="hm">定位</th><th>当前</th><th className="r hm">近一月</th><th className="hm">近一年走势</th><th>状态</th><th className="hm">判断标准</th><th className="hm">数据日</th></tr></thead>
          <tbody>
            {s.monitor.map((g: any) => {
              const L = lay[g.k];
              const tail = g.k === "pos" && df;
              const span = g.rows.length + (strip[g.k] ? 1 : 0) + (tail ? 1 : 0);
              const cell = (
                <td className="lay" rowSpan={span} onClick={() => go(L[5])}>
                  <small>{L[0]} · {L[1]}</small><b>{L[2]}</b><small>{L[3]}</small><small>{L[4]}</small>
                </td>
              );
              return [
                strip[g.k] && <tr key={`${g.k}-strip`} className="g0">{cell}<td className="strip" colSpan={8}>{strip[g.k]}</td></tr>,
                ...g.rows.map((r: any, i: number) => (
                  <tr key={`${g.k}-${r.name}`} className={`rw${!strip[g.k] && i === 0 ? " g0" : ""}`} onClick={(e) => { if (!(e.target as HTMLElement).closest("td.lay")) go(r.chart); }}>
                    {!strip[g.k] && i === 0 && cell}
                    <td className="nm">{r.name}</td><td className="rl hm">{r.role}</td><td className="vl" title={r.v}>{r.v}</td><td className="r hm">{r.chg}</td>
                    <td className="sp hm"><Spark v={r.sp} /></td>
                    <td><i className={lampClass(r.l)} />{r.w}</td>
                    <td className="ru hm" title={r.rule}>{r.rule}</td><td className="dt hm">{(r.date ?? "").slice(2)}</td>
                  </tr>
                )),
                tail && (
                  <tr key={`${g.k}-def`} className="rw" onClick={() => go("p2")}><td className="strip" colSpan={8}>
                    <div className={`bar8 dfs${s.guard ? " act" : ""}`}><span className="t">{s.guard ? "极度防御 · 已启用" : "极度防御名单 · 未启用"}</span>{df.list.map((x: any) => <span key={x.code || x.name}>{x.name}</span>)}</div>
                  </td></tr>
                ),
              ];
            })}
          </tbody>
        </table>
        <div className="ft">
          <div><h4>互相矛盾的地方</h4><ul>
            {s.conflicts.length ? s.conflicts.map((x: string) => <li key={x}>{x}</li>) : <li>没有明显矛盾</li>}
            {R?.warn.slice(0, 1).map((x: string) => <li key={x}>{x}</li>)}
          </ul></div>
          <div><h4>什么会改变判断</h4><ul>{s.triggers.slice(0, 5).map((t: any) => <li key={t.t}>{t.t} <em>→ {t.e}</em></li>)}</ul></div>
          <div><h4>怎么读这张表</h4><p><i className="lamp p" />利好、便宜或利成长{"\u3000"}<i className="lamp n" />不利、偏贵或利价值{"\u3000"}<i className="lamp" />中性<br />
            仓位看估值高低，方向看三因素，两者分开判断。<br />三项都不利时，仓位降到产品下限 {s.floor}%，只持有防御名单。<br />点任一行看对应图表。
            {warnings > 0 && <><br /><b>有数据没有取完，见任务日志。</b></>}
            {frozen > 0 && <><br /><b>{frozen} 项数据停更，见“数据状态”。</b></>}
          </p></div>
        </div>
        <div className="fn">按你设定的规则自动计算，仅供参考，不是投资建议。历史比例来自 {P.dates[0]?.slice(0, 4)} 年以来的回看，次数很少，只说明方向。</div>
      </div>
    </div>
  );
}

export function Combo({ d }: { d: Legacy }) {
  const s = d.system;
  return (
    <div className="kbox">
      <h4>仓位与方向的组合，历史上怎样</h4>
      <ScoreTable rows={s.combo.card} cur={s.combo.now} head="组合" />
      <div className="k0det">
        <div>
          <h4>互相矛盾的地方</h4>
          <ul className="blist">{s.conflicts.length ? s.conflicts.map((x: string) => <li key={x}>{x}</li>) : <li>没有明显矛盾</li>}</ul>
          <h4>较一个月前</h4>
          <ul className="blist">{s.changes.map((c: any) => <li key={c.k}>{c.k}：{c.a ?? "-"} → <b>{c.b}</b>{String(c.a) === String(c.b) ? "（没变）" : ""}</li>)}</ul>
        </div>
        <div>
          <h4>什么会改变判断</h4>
          <ul className="trig">{s.triggers.map((t: any) => <li key={t.t}><b>{t.t}</b><span>{t.e}</span></li>)}</ul>
        </div>
      </div>
    </div>
  );
}

export function Position({ d }: { d: Legacy }) {
  const s = d.system, P = s.position;
  return (
    <div className="kbox">
      <div className="k0head"><b>执行仓位 {s.run}{s.guard ? "，极度防御" : ""}</b> <small>估值对应 {P.lo}–{P.hi}%，产品下限 {s.floor}% · 估值分 {P.score}（{P.word}）· 截至 {P.asof} · {s.act}</small></div>
      <div className="gauge">
        {["0–20 很贵", "20–40 偏贵", "40–60 中性", "60–80 偏便宜", "80–100 很便宜"].map((t, i) => <span key={t} className={P.lo === i * 20 ? "on" : ""}>{t}</span>)}
        <i style={{ left: `${P.score}%` }} /><em style={{ left: `${s.floor}%` }}>产品下限 {s.floor}%</em>
      </div>
      <div className="btable free"><table className="kt">
        <thead><tr><th>估值指标</th><th className="r">当前</th><th>判断</th><th className="r">估值分</th><th className="r">权重</th><th>作用</th></tr></thead>
        <tbody>
          {P.items.map((x: any) => (
            <tr key={x.k}><td><Src to={x.chart}>{x.name}</Src></td><td className="r">{x.v}</td><td>{x.word}</td><td className="r">{x.s ?? "-"}</td><td className="r">{x.w}%</td><td>{x.k === "erp" ? "主指标" : "辅助"}</td></tr>
          ))}
        </tbody>
      </table></div>
      <h4>历史成绩单：不同仓位档出现后，万得全A 的表现</h4>
      <ScoreTable rows={P.card} cur={curBand(P)} head="参考仓位档" />
    </div>
  );
}

export function Defense({ d }: { d: Legacy }) {
  const s = d.system, df = s.defense, H: any[] = df.hist ?? [];
  const win = H.filter((h) => h.v > h.m).length;
  return (
    <div className="kbox">
      <div className="k0head"><b>{s.guard ? "已启用" : "未启用"}</b> <small>{s.guard ? `三因素全部不利。仓位降到 ${s.run}，只持有下面 ${df.list.length} 只` : `三因素全部不利时启用，现在 ${s.direction.bad} 项不利`}</small></div>
      <div className="btable free"><table className="kt">
        <thead><tr><th>股票</th><th>类别</th><th className="r">市值（亿）</th><th className="r">股息率</th><th className="r">市净率</th><th>主导资金</th><th>最近一季变动</th><th>备注</th></tr></thead>
        <tbody>
          {df.list.map((x: any) => {
            const o = x.own ?? [];
            return (
              <tr key={x.code || x.name}>
                <td><b>{x.name}</b> <small>{x.code}</small></td><td>{x.kind}</td>
                <td className="r">{o[2] ? num(o[2]) : "-"}</td><td className="r">{x.dy == null ? "-" : `${f2(x.dy)}%`}</td><td className="r">{x.pb == null ? "-" : f2(x.pb)}</td>
                <td>{o[0] || "-"}</td><td>{o[1] || "-"}</td><td className="nt">{x.note}</td>
              </tr>
            );
          })}
        </tbody>
      </table></div>
      {H.length > 0 && (
        <>
          <h4>三因素全部不利之后约半年，名单与万得全A 对比</h4>
          <div className="btable free"><table className="kt sc">
            <thead><tr><th>时期</th><th className="r">名单等权</th><th className="r">万得全A</th><th className="r">超额</th><th className="r">上涨家数</th><th>表现最差</th></tr></thead>
            <tbody>
              {H.map((h) => (
                <tr key={h.a}><td>{h.a} 至 {h.b}</td><td className="r">{signPct(h.v)}</td><td className="r">{signPct(h.m)}</td><td className="r"><b>{h.v == null || h.m == null ? "-" : `${f2s(h.v - h.m)}pct`}</b></td><td className="r">{h.up}/{h.n}</td><td>{h.worst}</td></tr>
              ))}
            </tbody>
          </table></div>
          <p className="knote"><b>怎么看：</b>{H.length} 次里有 {win} 次跑赢，跌市里抗跌，但不保证不亏。2014 年底那次三因素判断失误，市场大涨，名单明显跑输。<b>局限：</b>名单是现在选的，自带事后优势；刚上市或尚未上市的股票没有计入。股息率、市净率和历史表现截至 {df.date}，不随 Excel 刷新。</p>
        </>
      )}
    </div>
  );
}

export function Direction({ d }: { d: Legacy }) {
  const D = d.system.direction;
  return (
    <div className="kbox">
      <div className="k0head"><b>未来一年{D.verdict}</b> <small>{D.good} 个好，{D.bad} 个坏</small></div>
      <div className="chain c3">
        {D.parts.map((p: any) => (
          <div className="node" key={p.k}>
            <b>{p.name}</b> <Tri v={p.v} up="利好" dn="不利" mid="数据不足" />
            {p.ev.map((e: string) => <p key={e}>{e}</p>)}
            <Src to={p.chart}>看图</Src>
          </div>
        ))}
      </div>
      <p className="knote"><b>判定规则：</b>两项以上利好，大概率上升；两项不利，没有趋势性上涨动力；三项都不利，趋势性下跌。</p>
      <h4>历史成绩单：三因素不同组合出现后，万得全A 的表现</h4>
      <ScoreTable rows={D.card} cur={dirKey(D)} head="三因素" />
    </div>
  );
}

const TREND: Record<string, [string, number]> = { yes: ["成立", 1], bud: ["萌芽，未成立", 0], no: ["不成立", -1] };
const RATE: Record<string, [string, number]> = { down: ["下行，利成长", 1], up: ["上行，利价值", -1], flat: ["持平，不给方向", 0] };
const Chip = ({ t }: { t: [string, number] }) => <span className={`btag${t[1] > 0 ? " red" : t[1] < 0 ? " blue" : ""}`}>{t[0]}</span>;

/** 当前风格：定价权在谁手里，两个判定各自的依据。 */
export function StyleVerdict({ r }: { r: any }) {
  return (
    <div className="kbox">
      <div className="k0head"><b>{r.style}</b> <span className="btag">{r.manual ? `人工结论 · 引擎为 ${r.engine}` : "引擎结论，待你确认"}</span><small>{r.why} · 截至 {r.asof}</small></div>
      <div className="price"><small>定价权在谁手里</small><b>{r.pricer}</b><span>{r.pricer_why}。</span></div>
      <div className="k0det">
        <div className="jd">
          <h4>判定一：有没有明确的产业趋势（公募定价） <Chip t={TREND[r.trend]} /></h4>
          <ul className="blist">
            <li>行业偏离度高于 5 的主题 <b>{r.main.length}</b> 个，需要 3 个以上{r.main.length ? `：${r.main.map((m: any[]) => `${m[0]} ${m[1]}`).join("、")}` : `；目前最高是 ${r.top3}`}（{(r.log_date ?? "").slice(5)}）</li>
            <li>科创半导体偏离度 <b>{f2s(r.semi.now)}%</b>，近 20 日平均 {f2s(r.semi.avg)}%，{r.semi.up ? "趋势向上" : "没有站稳均线上方"}</li>
          </ul>
          <Src to="m5">行业偏离度</Src><Src to="s1">科创半导体</Src><Src to="f1">历史主线</Src>
        </div>
        <div className="jd">
          <h4>判定二：美债 10Y 往哪走（外资定价） <Chip t={RATE[r.rate]} /></h4>
          <ul className="blist">
            <li>美债 10Y 现为 <b>{f2(r.us)}%</b>，120 个交易日前 {f2(r.us0)}%，变动 {f2s(r.dus)}pct（{(r.us_date ?? "").slice(5)}）</li>
            <li>成长/价值比值 {r.gv_now}，在 242 日均线（{r.gv_ma_now}）{r.gvup ? "上方" : "下方"}；40 日收益差处 {r.odds ?? "-"} 分位</li>
          </ul>
          <Src to="n1">风格比价</Src><Src to="so1">成长/价值赔率</Src><Src to="f2">两个锚</Src>
        </div>
      </div>
      {r.warn.length > 0 && <div className="knote"><b>需要留意</b><ul>{r.warn.map((w: string) => <li key={w}>{w}</li>)}</ul></div>}
      <h4>历史成绩单：美债 10Y 方向与成长、价值</h4>
      <div className="btable free"><table className="kt sc">
        <thead><tr><th>美债 120 日方向</th><th className="r">同期成长跑赢</th><th className="r">之后 60 日成长跑赢</th><th className="r">之后 60 日中位差</th><th className="r">独立次数</th></tr></thead>
        <tbody>
          {r.rate_card.map((c: any, i: number) => {
            const on = ["down", "flat", "up"][i] === r.rate;
            return (
              <tr key={c.k} className={on ? "cur" : ""}>
                <td>{c.k} {on && <span className="btag red">现在</span>}</td><td className="r">{pctText(c.same)}</td>
                <td className="r"><Bar w={c.win || 0} /> {pctText(c.win)}</td><td className="r">{signPct(c.med)}</td><td className="r">{c.ep}</td>
              </tr>
            );
          })}
        </tbody>
      </table></div>
      <p className="knote">产业趋势这一项只有近两年的日度数据：{r.trend_card.map((t: any) => `${t.k}时，同期 20 日成长跑赢价值的比例 ${pctText(t.same)}`).join("；")}。它说明当下，不能预测之后。</p>
    </div>
  );
}

export function FundBehavior({ r }: { r: any }) {
  return (
    <div className="kbox">
      <p className="k0sum">现在在加仓的是 <b>{r.buy.join("、") || "没有"}</b>，在减仓的是 <b>{r.sell.join("、") || "没有"}</b>。定价权在 <b>{r.pricer}</b>。</p>
      <div className="btable free"><table className="kt sc">
        <thead><tr><th>资金</th><th>现在</th><th>证据</th><th>偏好什么</th><th>对应风格</th><th>历史例子</th></tr></thead>
        <tbody>
          {r.funds.map((f: any) => (
            <tr key={f.name} className={r.pricer.includes(f.name) ? "cur" : ""}>
              <td><b>{f.name}</b> {r.pricer.includes(f.name) && <span className="btag red">定价权</span>}</td>
              <td><Tri v={f.flow} up="加仓" dn="减仓" mid="不明显" /></td>
              <td className="nt">{f.ev}（{f.date}） <Src to={f.chart}>看图</Src></td>
              <td className="nt">{f.pref}</td><td>{f.style}</td><td className="nt">{f.case}</td>
            </tr>
          ))}
        </tbody>
      </table></div>
    </div>
  );
}

const STATE_TAG: Record<string, [string, string]> = { live: ["green", "随 Excel 刷新"], manual: ["", "需手动更新"], frozen: ["red", "停更"], none: ["red", "无数据"] };
const STATE_ORDER: Record<string, number> = { frozen: 0, none: 0, manual: 1, live: 2 };

export function DataStatus({ k }: { k: any }) {
  const L: any[] = k.status ?? [];
  const n = (s: string) => L.filter((x) => x.state === s).length;
  const stopped = n("frozen") + n("none");
  return (
    <div className="kbox">
      <p className="k0sum"><b>{n("live")}</b> 项随 Excel 刷新，<b>{n("manual")}</b> 项需手动更新，<b>{stopped}</b> 项停更{stopped ? "，暂用历史存档计算。" : "。"}</p>
      <div className="btable free"><table className="kt">
        <thead><tr><th>状态</th><th>指标</th><th>采用的列</th><th>来源</th><th>数据截至</th><th>图表</th><th>说明</th></tr></thead>
        <tbody>
          {[...L].sort((a, b) => STATE_ORDER[a.state] - STATE_ORDER[b.state]).map((x) => (
            <tr key={x.key}>
              <td><span className={`btag ${STATE_TAG[x.state]?.[0] ?? ""}`}>{STATE_TAG[x.state]?.[1] ?? x.state}</span></td>
              <td className="nt strong">{x.key}</td><td className="nt">{x.col === x.key ? "同左" : x.col}</td>
              <td>{x.src}<br /><small>{x.sheet}</small></td><td>{x.last}</td><td>{x.charts}</td><td className="nt">{x.note}</td>
            </tr>
          ))}
        </tbody>
      </table></div>
    </div>
  );
}

export function Journal({ d }: { d: Legacy }) {
  const J: any[] = [...(d.journal ?? [])].reverse();
  if (!J.length) return <p className="muted">还没有记录。</p>;
  const close: number[] = d.anchor?.close ?? [];
  const now = close[close.length - 1];
  return (
    <div className="btable"><table className="kt">
      <thead><tr><th>数据日</th><th className="r">万得全A</th><th className="r">此后涨跌</th><th className="r">估值分</th><th>执行仓位</th><th>方向</th><th>三因素</th><th>八段</th><th>风格</th><th>定价权</th></tr></thead>
      <tbody>
        {J.map((x) => (
          <tr key={x["数据日"]}>
            <td>{x["数据日"]}</td><td className="r">{x["万得全A"]}</td>
            <td className="r">{now && +x["万得全A"] ? `${f2s((now / x["万得全A"] - 1) * 100)}%` : "-"}</td>
            <td className="r">{x["估值分"]}</td><td>{x["执行仓位"]}{x["极度防御"] === "是" ? "，极度防御" : ""}</td><td>{x["方向"]}</td>
            <td>{x["三因素好"]} 好 {x["三因素坏"]} 坏</td><td>{x["八段"]}{x["八段来源"] === "人工" ? "（人工）" : ""}</td><td>{x["风格"]}</td><td>{x["定价权"]}</td>
          </tr>
        ))}
      </tbody>
    </table></div>
  );
}
