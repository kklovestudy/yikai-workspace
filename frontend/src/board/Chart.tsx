/* eslint-disable @typescript-eslint/no-explicit-any */
// 一张 ECharts 图：进入视口才初始化（旧看板的懒加载），随容器大小重绘，卸载时释放。
import * as echarts from "echarts";
import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { useChartTheme } from "../lib/chartStyle";

export interface ChartHandle {
  png: (name: string) => void;
}

interface Props {
  option: any;
  height: number;
  /** 缩放结束后回调视窗起点（日期字符串），n1 归一化重定基用 */
  onZoomStart?: (chart: echarts.ECharts, start: string | null) => void;
  /** 点图上的点或柱子（财务筛选：叙事分档筛选、散点进个股页） */
  onClick?: (params: any) => void;
}

function toDate(v: any): string | null {
  if (v == null) return null;
  if (typeof v === "string") return v.slice(0, 10);
  const d = new Date(+v > 1e11 ? +v : +v * 1000);
  const p = (x: number) => (x < 10 ? "0" : "") + x;
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

const ChartView = forwardRef<ChartHandle, Props>(function ChartView({ option, height, onZoomStart, onClick }, ref) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const zoomCb = useRef(onZoomStart);
  zoomCb.current = onZoomStart;
  const clickCb = useRef(onClick);
  clickCb.current = onClick;
  const [visible, setVisible] = useState(false);
  const theme = useChartTheme();
  const drawnTheme = useRef(theme);

  useImperativeHandle(ref, () => ({
    png: (name: string) => {
      const c = chart.current;
      if (!c) return;
      const bg = getComputedStyle(document.documentElement).getPropertyValue("--panel").trim() || "#fff";
      const a = document.createElement("a");
      a.href = c.getDataURL({ pixelRatio: 2, backgroundColor: bg });
      a.download = `${name}.png`;
      a.click();
    },
  }));

  useEffect(() => {
    const node = el.current;
    if (!node) return;
    if (!("IntersectionObserver" in window)) {
      setVisible(true);
      return;
    }
    const io = new IntersectionObserver((es) => {
      if (es.some((e) => e.isIntersecting)) {
        setVisible(true);
        io.disconnect();
      }
    }, { rootMargin: "200px 0px" });
    io.observe(node);
    return () => io.disconnect();
  }, []);

  useEffect(() => {
    if (!visible || !el.current) return;
    const c = echarts.init(el.current, null, { renderer: "canvas" });
    chart.current = c;
    let t: number | undefined;
    c.on("click", (p: any) => clickCb.current?.(p));
    c.on("datazoom", (e: any) => {
      const b = (e.batch && e.batch[0]) || e;
      window.clearTimeout(t);
      t = window.setTimeout(() => {
        let start = toDate(b.startValue);
        if (start == null) {
          const opt: any = c.getOption();
          const dz = opt?.dataZoom?.[0];
          start = toDate(dz?.startValue);
        }
        zoomCb.current?.(c, start);
      }, 160);
    });
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el.current);
    return () => {
      window.clearTimeout(t);
      ro.disconnect();
      c.dispose();
      chart.current = null;
    };
  }, [visible]);

  useEffect(() => {
    const c = chart.current;
    if (!c || !option) return;
    // 只是换了配色时，保住用户缩放到的区间和点掉的图例
    const prev: any = drawnTheme.current !== theme ? c.getOption() : null;
    drawnTheme.current = theme;
    c.setOption(option, { notMerge: true });
    if (!prev) return;
    if (prev.legend?.length) c.setOption({ legend: prev.legend.map((l: any) => ({ selected: l.selected })) });
    prev.dataZoom?.forEach((z: any, i: number) => c.dispatchAction({ type: "dataZoom", dataZoomIndex: i, start: z.start, end: z.end }));
  }, [option, visible, theme]);

  return <div ref={el} className="bchart" style={{ height }} />;
});

/** 一张图画不出来只影响它自己，换了数据自动重画。 */
export const Chart = forwardRef<ChartHandle, Props>(function Chart(props, ref) {
  return (
    <ErrorBoundary label="图表" resetKey={props.option}>
      <ChartView ref={ref} {...props} />
    </ErrorBoundary>
  );
});
