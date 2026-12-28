// 大势温度计和今日摘要卡片：首页和看板总览共用。单独成文件，首页不必加载图表库。
import { useContext, type ReactNode } from "react";
import type { Signals } from "../api/board";
import { f2, f2s } from "./charts";
import { GoContext } from "./go";

function Tag({ k, children }: { k: string; children: ReactNode }) {
  return <span className={`btag ${k}`}>{children}</span>;
}

export function Card({ k, v, s, alert, bar, go, onGo }: { k: string; v: ReactNode; s: ReactNode; alert?: boolean; bar?: number | null; go?: string; onGo?: () => void }) {
  const jump = useContext(GoContext);
  return (
    <a className={`bcard${alert ? " alert" : ""}`} href={go ? `#${go}` : onGo ? "#" : undefined} onClick={(e) => { e.preventDefault(); if (onGo) onGo(); else if (go) jump(go); }}>
      <div className="k">{k}</div>
      <div className="v">{v}</div>
      {bar != null && !isNaN(bar) && <div className="pbar"><i style={{ width: `${Math.max(0, Math.min(100, bar))}%` }} /></div>}
      <div className="s">{s}</div>
    </a>
  );
}
function Delta({ v }: { v: number | null }) {
  if (v == null || isNaN(v)) return null;
  return <span className={`delta ${v > 0 ? "up" : v < 0 ? "down" : ""}`}>{v > 0 ? "+" : ""}{v}</span>;
}

export function Thermo({ c }: { c: Signals }) {
  const T = c.thermo.value;
  const ep = c.erp.pct, sp = c.logbias.stop_pct;
  return (
    <div className="thermo">
      <div className="tt"><b>市场综合温度</b><span className="tv">{T}</span><small>{c.thermo.label} · 0=冰点（机会）/ 100=过热（拥挤）· 估值分位 + 行业广度 + 周RSI 等权</small></div>
      <div className="tbar"><i style={{ left: `${Math.max(0, Math.min(99, T))}%` }} /></div>
      <div className="tags">
        <b>分量：</b>
        {ep == null ? <Tag k="grey">估值 无数据</Tag> : ep > 70 ? <Tag k="green">估值 偏宜（分位 {ep}%）</Tag> : ep < 30 ? <Tag k="red">估值 偏贵（分位 {ep}%）</Tag> : <Tag k="grey">估值 中性（分位 {ep}%）</Tag>}
        {sp == null ? <Tag k="grey">广度 无数据</Tag> : sp > 40 ? <Tag k="stop">广度 偏弱（止损 {sp}%）</Tag> : <Tag k="grey">广度 健康（止损 {sp}%）</Tag>}
        {c.odds.g1 && <span>风格·成长/价值 <OddsTag t={c.odds.g1.tag} /></span>}
        {c.odds.g2 && <span>风格·双创/红利 <OddsTag t={c.odds.g2.tag} /></span>}
      </div>
    </div>
  );
}
function OddsTag({ t }: { t: { key: string; text: string } }) {
  return <Tag k={t.key === "hot" ? "red" : t.key === "dip" ? "green" : "grey"}>{t.text}</Tag>;
}

export function SummaryCards({ c, link = true }: { c: Signals; link?: boolean }) {
  const go = (id: string) => (link ? id : undefined);
  const a = c.anchor;
  const erpPct = c.erp.pct ?? 50;
  const erpTag = erpPct < 30 ? <Tag k="red">偏贵</Tag> : erpPct > 70 ? <Tag k="green">偏宜</Tag> : <Tag k="grey">中性</Tag>;
  const roll = c.roll3y;
  const rsi = c.rsi_w.value;
  const lb = c.logbias;
  const liq = c.liquidity;
  const odds = (title: string, g: Signals["odds"]["g1"], id: string) =>
    g && (
      <Card k={`${title} · 40日差`} go={go(id)} alert={g.tag.key === "hot"} bar={g.pct}
        v={<>{g.spread == null ? "-" : `${f2s(g.spread)}%`}<Delta v={g.delta} /></>}
        s={<>全样本分位 {g.pct == null ? "-" : `${g.pct}%`} · <OddsTag t={g.tag} /></>} />
    );
  const dv = c.dividend;
  return (
    <div className="bgroups">
      <div className="bgroup"><h3>大势估值</h3><div className="bcards">
        <Card k={`全A 收盘 · ${c.asof.slice(5)}`} go={go("m1")} alert={(a.dev ?? 0) > 18} v={f2(a.close)}
          s={<>偏离锚 {f2s(a.dev)}% · 距上轨 {f2s(a.up_dist)}%{a.near_upper && <> · <Tag k="red">逼近上轨</Tag></>}</>} />
        <Card k="A股ERP" go={go("n0")} bar={c.erp.pct}
          v={<>{c.erp.value == null ? "-" : f2s(c.erp.value)}<Delta v={c.erp.value != null && c.erp.prev != null ? +(c.erp.value - c.erp.prev).toFixed(2) : null} /></>}
          s={c.erp.value == null ? "越低越贵" : <>历史分位 {erpPct}% · 越低越贵 {erpTag}</>} />
        <Card k="三年滚动年化收益率" go={go("m4")} v={<>{roll == null ? "-" : f2s(roll)}<small>%</small></>}
          s={roll == null ? <Tag k="grey">无数据</Tag> : roll > 30 ? <Tag k="red">泡沫区</Tag> : roll < -10 ? <Tag k="green">抄底区</Tag> : <Tag k="grey">常态</Tag>} />
      </div></div>
      <div className="bgroup"><h3>情绪与广度</h3><div className="bcards">
        <Card k="周线 RSI 14" go={go("m3")} bar={rsi == null ? null : Math.max(0, Math.min(100, rsi))}
          v={<>{rsi == null ? "-" : f2(rsi)}<Delta v={rsi != null && c.rsi_w.prev != null ? +(rsi - c.rsi_w.prev).toFixed(1) : null} /></>}
          s={<>70 超买 / 30 超卖{c.rsi_w.prev != null ? ` · 上期 ${f2(c.rsi_w.prev)}` : ""} {rsi == null ? null : rsi >= 70 ? <Tag k="red">超买</Tag> : rsi <= 30 ? <Tag k="green">超卖</Tag> : <Tag k="grey">中性</Tag>}</>} />
        <Card k={`行业偏离度 ${(lb.date ?? "").slice(5)}`} alert={lb.overheated > 0} bar={lb.stop_pct}
          v={<><span className="hot">{lb.overheated}</span><small> 过热</small> · <span className="stop">{lb.stoploss}</span><small> 止损</small></>}
          s={<>广度：止损占比 {lb.stop_pct == null ? "-" : `${lb.stop_pct}%`}（上期 {lb.prev_stop}）· {lb.stop_names.length ? lb.stop_names.slice(0, 2).join("、") + (lb.stop_names.length > 2 ? " 等" : "") : "暂无"}，详见行业偏离度</>} />
        <Card k="剩余流动性（M2−GDP）" go={go("n3")} v={<>{liq.value == null ? "-" : f2s(liq.value)}<small>%</small></>}
          s={liq.value == null ? "M2同比−GDP同比" : <>季度环比 {liq.delta == null ? "-" : f2s(liq.delta)}pct {liq.delta == null ? <Tag k="grey">持平</Tag> : liq.delta > 0.2 ? <Tag k="blue">↑ 宽松</Tag> : liq.delta < -0.2 ? <Tag k="grey">↓ 收紧</Tag> : <Tag k="grey">持平</Tag>}</>} />
      </div></div>
      <div className="bgroup"><h3>风格赔率</h3><div className="bcards">
        {odds("成长 vs 价值", c.odds.g1, "so1")}
        {odds("双创50 vs 红利", c.odds.g2, "so2")}
        {dv && dv.spread != null && (
          <Card k="红利股债收益差 · σ位置" bar={dv.pos} v={`${f2s(dv.spread)}%`}
            s={<>{dv.band ?? "-"} {dv.key === "dip" ? <Tag k="green">低估</Tag> : dv.key === "hot" ? <Tag k="red">偏贵</Tag> : <Tag k="grey">中性</Tag>}</>} />
        )}
      </div></div>
    </div>
  );
}
