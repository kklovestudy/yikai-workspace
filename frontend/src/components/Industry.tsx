// 财务筛选的“行业”页签：申万一级的估值汇总和筹码家数，口径与《工作台.xlsx》的“行业汇总”“筹码行业”两页相同。
import { useState } from "react";
import { rowsOf, useIndustry, type Frame, type Row } from "../api/fin";
import { fmt, sortRows, type Col } from "../lib/fin";
import { nextSort, type SortState } from "./FinTable";

const summaryCols = (e3: number | null): Col[] => [
  { key: "sw_l1", label: "申万一级", fmt: "text" },
  { key: "公司数", label: "公司数", fmt: "int" },
  { key: "总市值", label: "总市值(亿)", fmt: "yi" },
  { key: "有预期公司数", label: "有预期公司数", fmt: "int", tip: "有一致预期、能反推出终局利润 L 的公司" },
  { key: "合计E3", label: `合计 ${e3 ?? "E3"}${e3 ? "E" : ""}(亿)`, fmt: "yi" },
  { key: "合计L", label: "合计 L(亿)", fmt: "yi", tip: "市值反推的终局利润，统一用中档折现率" },
  { key: "合计L/E3", label: "合计 L/E3", fmt: "x", tip: "整个行业在定价多大的终局。大于 1 表示市场预期利润继续增长" },
  { key: "PB中位数", label: "PB 中位数", fmt: "x" },
  { key: "动态PE中位数", label: "动态PE 中位数", fmt: "x1" },
  { key: "兑现率中位数", label: "兑现率中位数", fmt: "pct" },
  { key: "低估家数", label: "低估家数", fmt: "int", tip: "四项低估条件命中两项及以上" },
  { key: "兑现型家数", label: "兑现型家数", fmt: "int", tip: "符合“我的规则”" },
];

const chipCols = (f: Frame): Col[] => f.columns.map((key) =>
  key === "sw_l1" ? { key, label: "申万一级", fmt: "text" } : { key, label: key.replace(":", " "), fmt: "int" });

function Table({ rows, cols }: { rows: Row[]; cols: Col[] }) {
  const [sort, setSort] = useState<SortState>({ key: null, dir: 0 });
  return (
    <div className="tw">
      <table className="ft">
        <thead>
          <tr>
            {cols.map((c) => (
              <th key={c.key} className={c.fmt === "text" ? "l" : ""} title={c.tip} onClick={() => setSort(nextSort(sort, c.key))}>
                {c.label}{sort.key === c.key ? (sort.dir > 0 ? " ↑" : " ↓") : ""}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sortRows(rows, sort.key, sort.dir).map((r) => (
            <tr key={String(r.sw_l1)}>
              {cols.map((c) => <td key={c.key} className={c.fmt === "text" ? "l" : ""}>{fmt(r[c.key], c.fmt)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function IndustryTab() {
  const { data, error } = useIndustry();
  if (error) return <div className="banner info"><span>{(error as Error).message}</span></div>;
  if (!data) return <div className="card muted">读取中…</div>;
  return (
    <>
      <div className="card">
        <div className="ch"><h3>行业汇总</h3><small>申万一级，剔除 ST；点列头排序</small></div>
        <Table rows={rowsOf(data.summary)} cols={summaryCols(data.e3_year)} />
        <div className="note">合计 L/E3 只统计能反推出终局利润的公司，统一用中档折现率，行业之间才能比。</div>
      </div>
      {data.chip && (
        <div className="card">
          <div className="ch"><h3>筹码行业</h3><small>各行业有几家公司由哪类资金主导、最近一季哪类资金在加减仓</small></div>
          <Table rows={rowsOf(data.chip)} cols={chipCols(data.chip)} />
          <div className="note">单位是家数，A+H 只算一家。↑ 增持，↓ 减持，只统计变动达到阈值的公司。</div>
        </div>
      )}
    </>
  );
}
