// 把一个分页的序列长表还原成旧看板 data.js 的结构（与后端 modules/board/pages.py 的 to_legacy 同规则），
// 图表构建函数照旧看板原样读 d.anchor.close、d.macro[i].series 这些字段，画法和口径不必再翻译一遍。
import type { BoardPage } from "../api/board";

const MACRO_ORDER = ["A股风险指数", "A股风格", "中国大类资产价格走势", "剩余流动性与股市房市", "黄金与美债实际利率"];

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Legacy = Record<string, any>;

export function toLegacy(p: BoardPage): Legacy {
  const S = p.series;
  const v = (id: string) => S[id]?.values ?? [];
  const dt = (id: string) => S[id]?.dates ?? [];
  const m = p.charts.meta;
  const d: Legacy = { _page: p.key };

  if (S["anchor.close"]) {
    d.anchor = { dates: dt("anchor.close"), close: v("anchor.close"), ma1250: v("anchor.ma1250"), upper: v("anchor.upper"), lower: v("anchor.lower") };
    d.rsi_d = { dates: dt("rsi_d.rsi"), rsi: v("rsi_d.rsi") };
    d.rsi_w = { dates: dt("rsi_w.rsi"), rsi: v("rsi_w.rsi") };
    d.fund = { dates: dt("fund.close"), close: v("fund.close"), rolling3y: v("fund.rolling3y") };
    d.summary = m.summary;
  }
  if (m.macro) {
    // 宏观表在旧看板里按 macro[i] 下标取（n0..n4）；这里按固定顺序放，缺的页留空位
    d.macro = MACRO_ORDER.map((name) => {
      const e = m.macro.find((x: { name: string }) => x.name === name);
      if (!e) return null;
      const dense = e.series.filter((s: { mode: string }) => s.mode === "values");
      const dates: string[] = dense.length
        ? dt(dense[0].id)
        : Array.from(new Set<string>(e.series.flatMap((s: { id: string }) => dt(s.id)))).sort();
      return {
        name,
        dates,
        series: e.series.map((s: { id: string; label: string; mode: string }) =>
          s.mode === "values" ? { label: s.label, values: v(s.id) } : { label: s.label, points: dt(s.id).map((x, k) => [x, v(s.id)[k]]) },
        ),
      };
    });
  }
  if (p.tables.logbias_index) {
    const rows = p.tables.logbias_index.rows as string[][];
    d.logbias = { codes: rows.map((r) => r[0]), names: rows.map((r) => r[1]), dates: rows.length ? dt("logbias.0") : [], values: rows.map((_, i) => v(`logbias.${i}`)) };
    d.sectors = (m.sectors as { name: string; code: string }[]).map((s, i) => ({
      name: s.name, code: s.code, dates: dt(`sector.${i}.lnP`), lnP: v(`sector.${i}.lnP`), lnE: v(`sector.${i}.lnE`), dev: v(`sector.${i}.dev`),
    }));
  }
  // 筹码与周期、海外传导、风格判定、投资体系、判断记录：后端已经按旧结构给好，原样带上
  for (const k of ["chips", "overseas", "regime", "system", "journal"]) if (m[k]) d[k] = m[k];
  if (m.style_odds) {
    d.style_odds = {};
    for (const [key, sc] of Object.entries<Legacy>(m.style_odds)) {
      const g: Legacy = { ...sc, dates: dt(`style_odds.${key}.spread`) };
      for (const k of ["spread", "ma", "rsi", "rsi_ma", "hot", "dip"]) g[k] = v(`style_odds.${key}.${k}`);
      d.style_odds[key] = g;
    }
    d.dividend = { name: m.dividend.name, dates: dt("dividend.index") };
    for (const k of ["index", "spread", "mean", "band1u", "band1d", "band2u", "band2d"]) d.dividend[k] = v(`dividend.${k}`);
  }
  if (p.tables.liquor_forecast) {
    const t = p.tables.liquor_forecast;
    const keys = t.columns.map((c) => c.id);
    d.liquor = {
      forecast: t.rows.map((r) => Object.fromEntries(keys.map((k, i) => [k, r[i]]))),
      pe: { dates: dt("liquor.pe.pe"), close: v("liquor.pe.close"), pe: v("liquor.pe.pe") },
      maotai: { dates: dt("liquor.maotai.ratio"), ratio: v("liquor.maotai.ratio"), relpe: v("liquor.maotai.relpe") },
      boat: { left_dates: dt("liquor.boat.left"), left_vals: v("liquor.boat.left"), right_dates: dt("liquor.pe.close"), right_vals: v("liquor.pe.close"), ...m.boat },
    };
    d.hog = { dates: dt("hog.cpi"), cpi: v("hog.cpi"), sow: v("hog.sow"), ...m.hog };
  }
  return d;
}

/** 几个分页拼成一个旧结构：五个页签里的图来自不同分页。宏观表按固定下标取，逐个位置合并。 */
export function mergeLegacy(pages: BoardPage[]): Legacy {
  const out: Legacy = {};
  for (const p of pages) {
    const d = toLegacy(p);
    if (d.macro && out.macro) d.macro = d.macro.map((x: unknown, i: number) => x ?? out.macro[i]);
    Object.assign(out, d);
  }
  delete out._page;
  return out;
}
