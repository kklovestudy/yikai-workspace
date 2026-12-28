// 首页大标题和导语：只用看板已经算好的结论和信号拼句子，不接模型；缺什么就写缺什么。
import type { Signals, SystemBrief } from "../api/board";

const CN = ["零", "一", "两", "三", "四", "五", "六", "七", "八", "九", "十"];
const count = (n: number) => (n <= 10 ? CN[n] : `${n} `);

export function headline(c: Signals | null | undefined, stale: boolean, system?: SystemBrief | null): { title: string; lead: string } {
  if (!c) return { title: "还没有当天结论", lead: "看板生成后，这里写市场温度和跌破止损线的行业数。" };
  const { thermo, erp, logbias: lb, odds } = c;
  const temp = thermo.label === "中性" ? "市场温度中性" : `市场${thermo.label}`;
  const wide = lb.stop_pct != null;
  const second = !wide ? "行业广度没有数据"
    : lb.stoploss > 0 ? `${count(lb.stoploss)}个行业跌破止损线`
      : lb.overheated > 0 ? `${count(lb.overheated)}个行业过热`
        : "没有行业跌破止损线";
  const value = erp.pct == null ? "估值分位没有数据" : erp.pct > 70 ? "估值分位偏便宜" : erp.pct < 30 ? "估值分位偏贵" : "估值分位中性";
  const breadth = !wide ? "行业广度没有数据" : lb.stop_pct! > 40 ? "行业广度偏弱" : "行业广度健康";
  const g1 = odds.g1?.tag, g2 = odds.g2?.tag;
  const style = g1?.key === "mid" && g2?.key === "mid" ? "风格两项都在中性区间"
    : !g1 && !g2 ? "风格赔率没有数据"
      : `成长/价值${g1 && g1.key !== "none" ? g1.text : "没有数据"}，双创50/红利${g2 && g2.key !== "none" ? g2.text : "没有数据"}`;
  const prefix = stale ? `截至 ${c.asof.slice(5)}：` : "";
  // 投资体系结论取自另一个分页；数据日对不上说明它没跟着更新，退回只看信号
  if (system && system.data_date === c.asof) {
    const run = `执行仓位 ${system.run}${system.guard ? "，极度防御" : ""}`;
    const style = system.style ? `；风格${system.style}` : "";
    return {
      title: `${prefix}${system.head}`,
      lead: `${run}；牛熊第 ${system.stage} 段${style}。${temp}（综合温度 ${thermo.value}），${second}。`,
    };
  }
  return {
    title: `${prefix}${temp}，${second}`,
    lead: `综合温度 ${thermo.value}。${value}，${breadth}；${style}。`,
  };
}
