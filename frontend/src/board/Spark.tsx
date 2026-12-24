// 指标下面的细走势线：只画形状和最新一点，不带坐标，不加载图表库。
export function Spark({ values, label }: { values: number[] | undefined; label: string }) {
  if (!values || values.length < 2) return <svg viewBox="0 0 150 32" aria-hidden="true" />;
  const lo = Math.min(...values), hi = Math.max(...values);
  const x = (i: number) => (i / (values.length - 1)) * 147;
  const y = (v: number) => (hi === lo ? 16 : 29 - ((v - lo) / (hi - lo)) * 26);
  const d = values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join("");
  const last = values[values.length - 1];
  return (
    <svg viewBox="0 0 150 32" preserveAspectRatio="none" role="img" aria-label={`${label}走势`}>
      <path d={d} fill="none" stroke="currentColor" strokeWidth="1.3" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
      {/* 零长线段配圆头：横向拉伸时末点仍然是圆的 */}
      <path d={`M${x(values.length - 1).toFixed(1)} ${y(last).toFixed(1)}h0`} stroke="currentColor" strokeWidth="5" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}
