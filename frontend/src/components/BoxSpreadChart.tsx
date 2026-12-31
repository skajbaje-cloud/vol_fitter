import { useMemo } from "react";
import { YEAR_TICKS, fmtDay, spreadAt } from "../lib/rates";
import type { BoxOut, SpreadPoint } from "../types";
import { Plot, SERIES_COLORS, axis } from "./Plot";

const EARLIER = "#77766c", SURFACE = "#1a1a19";
const when = (b: BoxOut) => `${fmtDay(b.market_ts)} ${b.market_ts.slice(11, 16)}`;

/** Box spread over the curve by expiry: the chosen snap, the days before it in grey, and the mark. */
export function BoxSpreadChart({ now, earlier, mark }: { now: BoxOut; earlier: BoxOut[]; mark: SpreadPoint[] }) {
  const { data, layout } = useMemo(() => {
    const dots = (boxes: BoxOut[], name: string, color: string, size: number) => {
      const pts = boxes.flatMap((b) => b.points.map((p) => ({ b, p })));
      return {
        type: "scatter", mode: "markers", name, x: pts.map(({ p }) => Math.sqrt(p.tau)), y: pts.map(({ p }) => 1e4 * p.spread),
        customdata: pts.map(({ b, p }) => `${b.name} ${fmtDay(p.expiry)} ${p.expiry.slice(0, 4)}, ${p.n_strikes} strikes<br>snap ${when(b)}`),
        hovertemplate: "<b>%{y:.0f} bp</b><br>%{customdata}<extra></extra>", marker: { color, size, line: { color: SURFACE, width: size > 8 ? 2 : 1 } },
      };
    };
    const all = [now, ...earlier].flatMap((b) => b.points), last = Math.max(1, ...all.map((p) => p.tau));
    const xs = Array.from({ length: 60 }, (_, i) => (Math.sqrt(last) * (i + 1)) / 60);
    // The first months swing by tens of bp on a tick of price, so they don't set the scale.
    const seen = [...all.filter((p) => p.tau > 0.4).map((p) => 1e4 * p.spread), ...mark.map((m) => 1e4 * m.spread)];
    const lo = Math.min(...seen, 20), hi = Math.max(...seen, 60), ticks = YEAR_TICKS.filter(([t]) => t <= last * 1.05);
    return {
      data: [
        ...(earlier.length ? [dots(earlier, "Earlier snaps", EARLIER, 6)] : []),
        ...(mark.length ? [{
          type: "scatter", mode: "lines", name: "Your mark", x: xs, y: xs.map((x) => 1e4 * spreadAt(mark, x * x)),
          line: { color: SERIES_COLORS[1], width: 2 }, hovertemplate: "<b>%{y:.1f} bp</b><br>your mark<extra></extra>",
        }] : []),
        dots([now], `${now.name} ${when(now)}`, SERIES_COLORS[0], 10),
      ],
      layout: {
        margin: { l: 56, r: 18, t: 34, b: 40 }, showlegend: true, legend: { orientation: "h", x: 0, y: 1.12, traceorder: "reversed" },
        xaxis: axis({ tickvals: ticks.map(([t]) => Math.sqrt(t)), ticktext: ticks.map(([, s]) => s), range: [0.2, Math.sqrt(last) * 1.03], title: { text: "Expiry (square root of time)" }, zeroline: false }),
        yaxis: axis({ title: { text: "Spread over the curve, bp" }, range: [lo - 12, hi + 12], zeroline: false }),
      },
    };
  }, [now, earlier, mark]);
  return <Plot data={data} layout={layout} height={300} />;
}
