import { useMemo } from "react";
import { markFor, predictParams, zMove } from "../lib/dynamics";
import { X_LABELS, bidAskPoints, fittedCurve, hasFit, interp, midCurve, modelCurve, type Pt } from "../lib/smile";
import { fmtTs, seriesLabel } from "../lib/format";
import { fittedParams, fittedW } from "../lib/zquad";
import type { Compare, DynamicsMark, NameOut, SeriesSpec, SmileOut, XMode } from "../types";
import { Plot, SERIES_COLORS, axis } from "./Plot";

export type BaseMode = "quoted" | "predicted";

interface Props {
  series: SeriesSpec[];
  smiles: Record<number, SmileOut | undefined>;
  xMode: XMode;
  /** With two or more series, a second panel underneath (same x axis) compares each one with the baseline. */
  compare: Compare | null;
  /** "predicted": a series of the baseline's name and expiry at another snapshot is compared with the baseline's
   *  fit moved to that series' forward by the dynamics model, rather than with the baseline as quoted. */
  baseMode: BaseMode;
  names: NameOut[];
  marks: DynamicsMark[];
}

/** Can `spec` be compared with a predicted baseline at all (same name and expiry, another snapshot)? */
export const predictable = (spec: SeriesSpec, base: SeriesSpec) =>
  spec.id !== base.id && spec.name === base.name && spec.expiry === base.expiry && spec.snapshot !== base.snapshot;

/** The baseline's fit moved to s's forward, drawn at s's own strikes; or why it can't be. */
function predictedBase(base: SmileOut, s: SmileOut, xMode: XMode, mark: DynamicsMark | null):
  { curve: Pt[]; u: number; dlnF: number } | { why: string } {
  const p = fittedParams(base);
  const F0 = base.params.forward, F1 = s.params.forward, T = base.T;
  if (!p) return { why: "the baseline expiry has no stored fit" };
  if (!mark) return { why: "no dynamics coefficients are stored (run scripts/estimate_dynamics.py)" };
  if (F0 == null || F1 == null || T == null || T <= 0) return { why: "a forward or T is missing" };
  const u = zMove(F0, F1, p.atm, T);
  return { curve: modelCurve(s, predictParams(p, u, mark), fittedW(base), xMode), u, dlnF: Math.log(F1 / F0) };
}

const LEVELS_PX = 440, COMPARE_PX = 240;

function scatter(pts: Pt[], name: string, color: string, symbol: string, label: string, legendgroup: string) {
  return {
    x: pts.map((p) => p.x), y: pts.map((p) => p.y), customdata: pts.map((p) => p.strike),
    mode: "markers", type: "scatter", name, legendgroup,
    marker: { color, size: 7, symbol, line: { color, width: 1.2 } },
    hovertemplate: `K %{customdata:,.0f}<br>x %{x:.3f}<br>IV %{y:.2%}<extra>${label}</extra>`,
  };
}

function line(pts: Pt[], name: string, color: string, label: string, fmt: string, smooth = false) {
  return {
    x: pts.map((p) => p.x), y: pts.map((p) => p.y), customdata: pts.map((p) => p.strike),
    mode: smooth ? "lines" : "lines+markers", type: "scatter", name,
    line: { color, width: 2 }, marker: { color, size: 5 },
    hovertemplate: `K %{customdata:,.0f}<br>x %{x:.3f}<br>%{y:${fmt}}<extra>${label}</extra>`,
  };
}

export function SmileChart({ series, smiles, xMode, compare, baseMode, names, marks }: Props) {
  const stacked = compare !== null && series.length > 1;

  const { data, notes } = useMemo(() => {
    const traces: unknown[] = [];
    const notes = new Set<string>();
    const baseline = series.find((s) => s.baseline) ?? series[0];
    // A "fitted" series compares by its model curve, anything else by its mid.
    const curveOf = (spec: SeriesSpec, s: SmileOut) => (spec.type === "fitted" ? fittedCurve(s, xMode) : midCurve(s, xMode));
    const baseSmile = baseline ? smiles[baseline.id] : undefined;
    const baseCurve = baseSmile ? curveOf(baseline, baseSmile) : [];
    const ratio = compare === "ratio";

    series.forEach((spec, idx) => {
      const s = smiles[spec.id];
      if (!s) return;
      const color = SERIES_COLORS[idx % SERIES_COLORS.length];
      const label = seriesLabel(spec);
      if (spec.type === "fitted" && !hasFit(s)) {
        notes.add(`${label}: no stored fit for this expiry yet (fit it from the Underlyings tab).`);
        return;
      }

      // Top panel: the smile itself.
      if (spec.type === "bidask") {
        const { bid, ask } = bidAskPoints(s, xMode);
        traces.push(scatter(bid, `${label} bid`, color, "triangle-down", label, String(spec.id)));
        traces.push(scatter(ask, `${label} ask`, color, "triangle-up-open", label, String(spec.id)));
      } else if (spec.type === "fitted") {
        traces.push(line(fittedCurve(s, xMode), `${label} fitted`, color, label, ".2%", true));
      } else {
        traces.push(line(midCurve(s, xMode), `${label} mid`, color, label, ".2%"));
      }

      // Bottom panel: against the baseline, on the same x axis.
      if (!stacked) return;
      if (spec.id === baseline.id) {
        const xs = baseCurve.map((p) => p.x);
        traces.push({ x: xs, y: xs.map(() => (ratio ? 1 : 0)), yaxis: "y2", mode: "lines", type: "scatter", showlegend: false,
          line: { color, width: 1.5, dash: "dot" }, hoverinfo: "skip" });
        return;
      }
      let ref = baseCurve;
      if (baseMode === "predicted" && baseSmile) {
        if (!predictable(spec, baseline)) {
          notes.add(`${label}: compared with the baseline as quoted (a prediction needs the baseline's underlying and expiry at another snapshot).`);
        } else {
          const mark = markFor(spec.name, names, marks);
          const pred = predictedBase(baseSmile, s, xMode, mark);
          if ("why" in pred) {
            notes.add(`${label}: compared with the baseline as quoted, because ${pred.why}.`);
          } else {
            ref = pred.curve;
            const baseIdx = series.findIndex((x) => x.id === baseline.id);
            const baseColor = SERIES_COLORS[baseIdx % SERIES_COLORS.length];
            traces.push({ ...line(pred.curve, `${seriesLabel(baseline)} predicted at ${fmtTs(spec.snapshot).slice(5, 16)}`, baseColor,
              `predicted from ${seriesLabel(baseline)}`, ".2%", true), line: { color: baseColor, width: 1.8, dash: "dash" } });
            const fitW = fittedW(baseSmile), markW = mark?.smile_w ?? 0;
            notes.add(`${label}: baseline predicted for a forward move of ${(pred.dlnF * 100).toFixed(2)}% (u = ${pred.u.toFixed(3)}), `
              + `with the ${mark?.group_name} coefficients of ${fmtTs(mark?.created_ts).slice(0, 10)}.`
              + (Math.abs(fitW - markW) > 1e-9 ? ` Those were estimated on fits with w = ${markW}; this fit has w = ${fitW}.` : ""));
          }
        }
      }
      const pts = curveOf(spec, s)
        .map((p) => ({ ...p, base: interp(ref, p.x) }))
        .filter((p) => p.base != null && (!ratio || p.base > 0))
        .map((p) => ({ ...p, y: ratio ? p.y / (p.base as number) : p.y - (p.base as number) }));
      traces.push({ ...line(pts, `${label} ${ratio ? "÷" : "−"} baseline`, color, label, ratio ? ".3f" : "+.2%"), yaxis: "y2", showlegend: false });
      if (xMode === "strike" && s.name !== baseSmile?.name)
        notes.add("Strikes of different underlyings aren't comparable: use delta, z or moneyness to compare across names.");
    });
    return { data: traces, notes: [...notes] };
  }, [series, smiles, xMode, compare, stacked, baseMode, names, marks]);

  const height = stacked ? LEVELS_PX + COMPARE_PX : LEVELS_PX;
  const layout = useMemo(() => {
    const split = COMPARE_PX / (LEVELS_PX + COMPARE_PX);      // share of the figure the bottom panel gets
    return {
      margin: { l: 60, r: 16, t: 10, b: 44 },
      xaxis: axis({ title: { text: X_LABELS[xMode] }, anchor: stacked ? "y2" : "y" }),
      yaxis: axis({ title: { text: "implied vol" }, tickformat: ".0%", domain: stacked ? [split + 0.06, 1] : [0, 1] }),
      ...(stacked && {
        yaxis2: axis({
          domain: [0, split - 0.02],
          title: { text: `${compare === "ratio" ? "÷" : "−"} ${baseMode === "predicted" ? "predicted " : ""}baseline` },
          tickformat: compare === "ratio" ? ".2f" : "+.1%",
        }),
      }),
      legend: { orientation: "h", y: -70 / height, font: { size: 10.5 } },
    };
  }, [xMode, stacked, compare, height, baseMode]);

  return (
    <>
      <Plot data={data} layout={layout} height={height + 40} />
      {notes.map((n) => (
        <div key={n} className="note">{n}</div>
      ))}
    </>
  );
}
