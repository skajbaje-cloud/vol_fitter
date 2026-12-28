import { useMemo } from "react";
import { changes, fmtBp, fmtDay } from "../lib/rates";
import type { CurvePoint } from "../types";
import { Plot, SERIES_COLORS, axis } from "./Plot";

export interface CurveLine { label: string; points: CurvePoint[] }

// Square root of time spreads out the front, where most expiries are.
const TICKS: [number, string][] = [[1 / 12, "1M"], [0.25, "3M"], [0.5, "6M"], [1, "1Y"], [2, "2Y"], [3, "3Y"], [5, "5Y"], [10, "10Y"], [20, "20Y"], [30, "30Y"]];

/** Zero rate by maturity: the chosen snap, and an earlier one to compare with. */
export function RateCurveChart({ now, before }: { now: CurveLine; before: CurveLine | null }) {
  const { data, layout } = useMemo(() => {
    const moved = changes(now.points, before?.points);
    const about = (p: CurvePoint, change: boolean) => `${p.tenor}, ${fmtDay(p.maturity)} ${p.maturity.slice(0, 4)}`
      + (change && before && moved.has(p.tenor) ? `<br>${fmtBp(moved.get(p.tenor))} bp since ${before.label}` : "");
    const line = (c: CurveLine, color: string, extra: Record<string, unknown>) => ({
      type: "scatter", mode: "lines+markers", name: c.label,
      x: c.points.map((p) => Math.sqrt(p.tenor_years)), y: c.points.map((p) => 100 * p.zero_rate),
      customdata: c.points.map((p) => about(p, c === now)),
      hovertemplate: "<b>%{y:.3f}%</b>  %{fullData.name}<br>%{customdata}<extra></extra>",
      line: { color, width: 2, ...extra }, marker: { color, size: 8, line: { color: "#1a1a19", width: 2 } },
    });
    const longest = Math.max(...[...now.points, ...(before?.points ?? [])].map((p) => p.tenor_years));
    const ticks = TICKS.filter(([t]) => t <= longest * 1.02);
    return {
      data: [...(before ? [line(before, SERIES_COLORS[1], { dash: "dot" })] : []), line(now, SERIES_COLORS[0], {})],
      layout: {
        margin: { l: 56, r: 18, t: 34, b: 40 }, hoverdistance: 40,
        showlegend: true, legend: { orientation: "h", x: 0, y: 1.12, traceorder: "reversed" },
        xaxis: axis({ tickvals: ticks.map(([t]) => Math.sqrt(t)), ticktext: ticks.map(([, s]) => s), title: { text: "Maturity (square root of time)" }, zeroline: false }),
        yaxis: axis({ title: { text: "Zero rate, % continuous" }, tickformat: ".2f", zeroline: false }),
      },
    };
  }, [now, before]);
  return <Plot data={data} layout={layout} height={330} />;
}
