import { useEffect, useRef } from "react";
import { init } from "../lib/echarts";
import type { EChartsCoreOption, EChartsType } from "../lib/echarts";

interface EChartProps {
  option: Record<string, unknown>;
  onError: (message: string) => void;
  /** 图表高度，默认 380；宽屏下结果区更宽，图也不至于被压扁。 */
  height?: number;
}

/** ECharts 容器：负责初始化、配置更新、尺寸自适应与销毁。 */
export function EChart({ option, onError, height = 380 }: EChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    let chart: EChartsType;
    try {
      chart = init(container);
      chart.setOption(option as unknown as EChartsCoreOption, { notMerge: true });
    } catch (err: unknown) {
      onError(err instanceof Error ? err.message : String(err));
      return;
    }

    const handleResize = () => {
      chart.resize();
    };
    window.addEventListener("resize", handleResize);

    const observer =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(handleResize);
    observer?.observe(container);

    return () => {
      window.removeEventListener("resize", handleResize);
      observer?.disconnect();
      chart.dispose();
    };
  }, [option, onError]);

  return <div ref={containerRef} style={{ width: "100%", height }} />;
}
