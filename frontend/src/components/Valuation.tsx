// 历史估值分位（PB）：分位条加走势图。个股页用整张卡，名单旁的预览只用分位条。
import { useMemo, useState } from "react";
import { useValuation, type WindowStat } from "../api/fin";
import { Chart } from "../board/Chart";
import { fmt } from "../lib/fin";

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
}

export function PctBlock({ w, title }: { w: WindowStat; title: string }) {
  return (
    <div>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <b>{title}</b>
        <small>{w.freq === "M" ? "月度" : "季度"} · {w.points} 个点 · {w.start} 起</small>
      </div>
      {w.percentile != null ? (
        <>
          <div className="pctbar"><i style={{ left: `${Math.min(99, w.percentile * 100)}%` }} /></div>
          <small>当前 PB {fmt(w.current, "x")} · 分位 <b>{(w.percentile * 100).toFixed(0)}%</b> · 区间 {fmt(w.min, "x")} ~ {fmt(w.max, "x")} · 中位数 {fmt(w.median, "x")}</small>
        </>
      ) : <small className="muted">{w.note}</small>}
    </div>
  );
}

export function Valuation({ code }: { code: string }) {
  const v = useValuation(code);
  const [win, setWin] = useState<"5y" | "all">("5y");
  const option = useMemo(() => {
    if (!v.data || !v.data.ok) return null;
    const soft = css("--soft"), line = css("--line");
    return {
      grid: { left: 44, right: 16, top: 16, bottom: 28 },
      tooltip: { trigger: "axis" },
      xAxis: { type: "category", data: v.data.series.map((p) => p[0]), axisLabel: { color: soft } },
      yAxis: { type: "value", scale: true, axisLabel: { color: soft }, splitLine: { lineStyle: { color: line, type: "dashed" } } },
      series: [{ type: "line", name: "PB", data: v.data.series.map((p) => +p[1].toFixed(3)), showSymbol: false, lineStyle: { color: css("--c1"), width: 1.6 } }],
    };
  }, [v.data]);
  if (v.isLoading) return <div className="card"><h3>历史估值分位</h3><small className="muted">读取财务数据库…</small></div>;
  const data = v.data;
  return (
    <div className="card">
      <div className="ch">
        <h3>历史估值分位（PB）</h3>
        {data?.ok && (
          <div className="seg">
            <button className={win === "5y" ? "on" : ""} onClick={() => setWin("5y")}>近 5 年</button>
            <button className={win === "all" ? "on" : ""} onClick={() => setWin("all")}>全部历史</button>
          </div>
        )}
      </div>
      {!data || !data.ok ? (
        <div className="banner info"><span>{data && !data.ok ? data.reason : "财务数据库暂不可用"}</span></div>
      ) : (
        <>
          <PctBlock w={data.windows[win]} title={win === "5y" ? "近 5 年" : "全部历史"} />
          {option && <Chart option={option} height={220} />}
          <small className="muted">来源：财务数据库（只读）· {data.source}；当前值为 wb 最近一次行情快照的 PB（{data.current_date ?? "-"}）。PE 分位不做（库里没有历史 PE 快照）。</small>
        </>
      )}
    </div>
  );
}
