// 看板页的五个页签：按投资体系排，一个页签里的图可以来自不同的数据分页。
// 顺序、分组标题和折叠区照 A股看板.html（2026-12-28 版）的 TAB_DEFS。

export type TabKey = "overview" | "trend" | "chips" | "style" | "thematic";

/** 分组标题。need 表示这一组只有算出了对应内容才显示。 */
export interface Heading {
  id: string;
  head: string;
  desc?: string;
}
/** 默认收起的一组。 */
export interface Fold {
  id: string;
  fold: string;
  items: string[];
}
/** 字符串是面板 id（任一数据分页里的）；ctx 是八段页顶上的“大势背景”一句话。 */
export type Item = string | Heading | Fold;

export const TABS: { key: TabKey; label: string; items: Item[] }[] = [
  { key: "overview", label: "总结论", items: ["c0"] },
  {
    key: "trend",
    label: "① 大势研判",
    items: [
      { id: "g-pos", head: "仓位：现在贵不贵", desc: "只看估值。ERP 是主指标，五年之锚、基金三年年化、周线 RSI 作辅助。" },
      "p0", "p2", "p1", "n0", "m1", "m4", "m3", "m2",
      { id: "f-summary", fold: "旧版首页：综合温度计与数字卡片（仅供对照）", items: ["summary"] },
      { id: "g-dir", head: "方向：未来一年涨还是跌", desc: "只看三因素：风险溢价、社会流动性、企业盈利。" },
      "d0", "k2", "k10", "k4", "k5", "n3",
      { id: "g-both", head: "合起来看", desc: "仓位与方向的组合历史上怎样，什么会改变判断。" },
      "c1",
    ],
  },
  {
    key: "chips",
    label: "② 牛熊八段",
    items: [
      { id: "g-stage", head: "走到第几段", desc: "把大势细化成八个小周期，每一段对应不同的做法。" },
      "ctx", "k0", "k1",
      { id: "g-money", head: "判断阶段的资金证据", desc: "两融、开户、新基金、增减持和推动效率。" },
      "k6", "k7", "k8", "k9",
    ],
  },
  {
    key: "style",
    label: "③ 风格研判",
    items: [
      { id: "g-style", head: "风格结论", desc: "以资金为基础，看谁在给股票定价。" },
      "f0",
      { id: "g-funds", head: "基础：谁在买，谁在卖", desc: "五大部门的钱通过不同机构进出股市，每类资金的偏好不同，留下来的主力决定风格。" },
      "g0", "k3",
      { id: "f-funds", fold: "展开：各类资金的季度加减仓、行业与个股明细", items: ["k12", "k13"] },
      { id: "g-one", head: "判定一：有没有明确的产业趋势", desc: "有趋势时由公募基金定价。看主线数量，以及科创半导体是否站稳均线。" },
      "m5", "s1", "f1",
      { id: "f-crowd", fold: "展开：机构拥挤度、风格四阶段复盘", items: ["f4", "f3"] },
      { id: "g-two", head: "判定二：美债 10Y 往哪走", desc: "美债决定外资的配置，进而影响成长与价值的比价。" },
      "n1", "so1", "so2", "f2",
      { id: "f-abroad", fold: "展开：海外资金怎样传导到 A股（汇率、结汇、美股）", items: ["k11", "k14", "k15", "k16", "k17"] },
    ],
  },
  {
    key: "thematic",
    label: "行业与大类",
    items: [
      { id: "g-sector", head: "板块均线偏离度", desc: "收盘价相对 20 日均线的位置。科创半导体在“风格研判”页。" },
      "s0", "s2", "s3", "s4",
      { id: "g-asset", head: "大类资产与红利", desc: "房、股、债、黄金，以及红利资产的择时。" },
      "n2", "n4", "n5", "liq", "lqs", "lqt", "lq1", "lq2", "lq3", "hogh", "hog",
      { id: "g-data", head: "数据状态", desc: "每条数据从哪里来、更新到哪天、需不需要你处理。" },
      "k18", "k19",
    ],
  },
];

/** 一个页签里所有的面板 id，含折叠区里的。 */
export function panelIds(items: Item[]): string[] {
  return items.flatMap((x) => (typeof x === "string" ? [x] : "items" in x ? x.items : []));
}

const PANEL_TAB = new Map<string, TabKey>(TABS.flatMap((t) => panelIds(t.items).map((id) => [id, t.key] as const)));

export function tabOf(panel: string): TabKey | undefined {
  return PANEL_TAB.get(panel);
}

export function isTab(key: string): key is TabKey {
  return TABS.some((t) => t.key === key);
}

/** 到某张图的链接：页签按面板 id 找，跳过去以后滚到它。 */
export function panelLink(panel: string) {
  return { to: `/board/${tabOf(panel) ?? "overview"}`, state: { panel } };
}
