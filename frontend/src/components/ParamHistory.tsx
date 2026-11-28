import { type ReactNode, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { fmtTs } from "../lib/format";
import { markFor } from "../lib/dynamics";
import {
  type Fit, type FwdMode, HIST_PARAMS, type PredFit, type TimeWindow, WINDOW_PRESETS, type WindowPreset,
  defaultExpiries, expiriesOf, fwdPoints, isGood, ols, predFit, predPoints, seriesOf, snapshotMoves, windowBounds,
} from "../lib/paramHistory";
import type { DynamicsMark, NameOut, ParamHistoryRow } from "../types";
import { Plot, SERIES_COLORS, axis } from "./Plot";
import { Seg } from "./Seg";

export type HistoryMode = "time" | "fwd" | "pred";

interface Props {
  mode: HistoryMode;               // params against snapshot time, against the forward, or actual vs predicted change
  names: NameOut[];
  viewSwitch: ReactNode;
  active: boolean;                 // on screen: re-read each time it comes into view (new snapshots land)
}

const MAX_EXPIRIES = SERIES_COLORS.length;
const isoDay = (ts: string | null | undefined) => (ts ? ts.slice(0, 10) : "");
const daysBefore = (day: string, n: number) => new Date(Date.parse(day) - n * 864e5).toISOString().slice(0, 10);

/** Fitted smile params of one name across snapshots in a time window, one colour per expiry. */
export function ParamHistory({ mode, names, viewSwitch, active }: Props) {
  const [name, setName] = useState(names[0]?.name ?? "");
  const [win, setWin] = useState<TimeWindow>({ preset: "1M", from: "", to: "" });
  const [fwdMode, setFwdMode] = useState<FwdMode>("levels");
  const [withFailed, setWithFailed] = useState(false);
  const [rows, setRows] = useState<ParamHistoryRow[] | null>(null);
  const [picked, setPicked] = useState<string[] | null>(null);   // null: the default 1M/3M/6M/1Y set
  const [error, setError] = useState("");
  const [marks, setMarks] = useState<DynamicsMark[] | null>(null);

  useEffect(() => {
    if (names.length && !names.some((n) => n.name === name)) setName(names[0].name);
  }, [names, name]);

  useEffect(() => {
    if (mode === "pred" && active) api.dynamics().then(setMarks, () => setMarks([]));
  }, [mode, active]);
  const mark = marks ? markFor(name, names, marks) : null;

  const latest = names.find((n) => n.name === name)?.last_snapshot_ts;
  const { start, end } = windowBounds(win, latest);

  useEffect(() => {
    if (!active || !name) return;
    let live = true;
    setError("");
    api.paramHistory(name, start, end).then(
      (r) => live && setRows(r),
      (e: Error) => live && (setRows([]), setError(e.message)),
    );
    return () => { live = false; };
  }, [active, name, start, end, latest]);

  const avail = useMemo(() => expiriesOf(rows ?? []), [rows]);
  const shown = useMemo(() => {
    const keep = (picked ?? []).filter((e) => avail.includes(e));
    return (keep.length ? keep : defaultExpiries(rows ?? [])).sort();
  }, [picked, avail, rows]);
  const toggle = (e: string) => {
    const next = shown.includes(e) ? shown.filter((x) => x !== e) : [...shown, e];
    if (next.length <= MAX_EXPIRIES) setPicked(next);
  };
  const colorOf = (e: string) => SERIES_COLORS[shown.indexOf(e) % SERIES_COLORS.length];

  const setPreset = (preset: WindowPreset) => setWin((w) => (preset !== "custom" || w.from ? { ...w, preset }
    : { preset, from: daysBefore(isoDay(latest) || new Date().toISOString().slice(0, 10), 30), to: isoDay(latest) }));

  const nSnaps = useMemo(() => new Set((rows ?? []).map((r) => r.snapshot_ts)).size, [rows]);
  const nFailed = useMemo(() => (rows ?? []).filter((r) => shown.includes(r.expiry_date) && r.fit_status && !isGood(r)).length, [rows, shown]);

  return (
    <>
      <div className="toolbar">
        {viewSwitch}
        <label className="field"><span className="field-label">Underlying</span>
          <select value={name} onChange={(e) => { setName(e.target.value); setPicked(null); }}>
            {names.map((n) => <option key={n.name}>{n.name}</option>)}
          </select>
        </label>
        <div className="field"><span className="field-label">Window{latest ? " (back from last snapshot)" : ""}</span>
          <div className="window-dates">
            <Seg label="Time window" value={win.preset} onChange={setPreset} options={WINDOW_PRESETS} />
            {win.preset === "custom" && (
              <>
                <input type="date" aria-label="From" value={win.from} max={win.to || undefined} onChange={(e) => setWin({ ...win, from: e.target.value })} />
                <span className="muted">to</span>
                <input type="date" aria-label="To" value={win.to} min={win.from || undefined} onChange={(e) => setWin({ ...win, to: e.target.value })} />
              </>
            )}
          </div>
        </div>
        {mode === "fwd" && (
          <div className="field"><span className="field-label">Regress</span>
            <Seg label="Regression" value={fwdMode} onChange={setFwdMode} options={[
              { value: "levels", label: "Levels" }, { value: "changes", label: "Snap-to-snap changes" }]} />
          </div>
        )}
        {mode !== "time" && (
          <label className="check-field" title="Failed fits still store their last params; by default they are left out.">
            <input type="checkbox" checked={withFailed} onChange={(e) => setWithFailed(e.target.checked)} /> Include failed fits
          </label>
        )}
        {mode === "pred" && marks && (
          <div className="field"><span className="field-label">Coefficients</span>
            <span className="mono toolbar-text">{mark
              ? `${mark.group_name}${mark.group_name !== groupOf(names, name) ? " (fallback)" : ""} · ${fmtTs(mark.created_ts).slice(0, 10)} · w ${mark.smile_w ?? 0}`
              : "none stored: run scripts/estimate_dynamics.py"}</span>
          </div>
        )}
        <span className="muted toolbar-hint">
          {rows === null ? "Loading…" : `${nSnaps} snapshot${nSnaps === 1 ? "" : "s"}${nFailed ? ` · ${nFailed} failed fit${nFailed === 1 ? "" : "s"} ${mode === "time" ? "hollow" : withFailed ? "included" : "left out"}` : ""}`}
        </span>
        <div className="field" style={{ flexBasis: "100%" }}>
          <span className="field-label">Expiries (up to {MAX_EXPIRIES})</span>
          <div className="chip-row">
            {avail.map((e) => {
              const on = shown.includes(e);
              return (
                <button key={e} type="button" className={`chip${on ? " active" : ""}`} aria-pressed={on} onClick={() => toggle(e)}
                  disabled={!on && shown.length >= MAX_EXPIRIES}>
                  {on && <i style={{ background: colorOf(e) }} />}{e}
                </button>
              );
            })}
            {rows && !avail.length && <span className="muted">No snapshots in this window.</span>}
          </div>
        </div>
      </div>
      {error && <div className="note error">{error}</div>}
      {rows && shown.length > 0 && mode === "time" && <TimeCharts rows={rows} expiries={shown} colorOf={colorOf} />}
      {rows && shown.length > 0 && mode === "fwd" && <FwdCharts rows={rows} expiries={shown} colorOf={colorOf} mode={fwdMode} withFailed={withFailed} />}
      {rows && shown.length > 0 && mode === "pred" && mark && <PredCharts rows={rows} expiries={shown} colorOf={colorOf} mark={mark} withFailed={withFailed} />}
    </>
  );
}

// ---- params against snapshot time ----

const TIME_ROWS = [{ key: "forward" as const, label: "forward", unit: "", scale: 1, tick: ",.4~r", hover: ",.4f" }, ...HIST_PARAMS];
const ROW_PX = 150;

function TimeCharts({ rows, expiries, colorOf }: { rows: ParamHistoryRow[]; expiries: string[]; colorOf: (e: string) => string }) {
  const fig = useMemo(() => {
    const n = TIME_ROWS.length, gap = 0.035;
    const layout: Record<string, unknown> = { margin: { l: 62, r: 12, t: 10, b: 34 }, showlegend: false, annotations: [] };
    const data: unknown[] = [];
    TIME_ROWS.forEach((p, i) => {
      const id = i === 0 ? "" : String(i + 1);
      const top = 1 - i / n, bottom = 1 - (i + 1) / n;
      layout[`xaxis${id}`] = axis({ anchor: `y${id}`, matches: i ? "x" : undefined, type: "date", showticklabels: i === n - 1,
        rangebreaks: [{ bounds: ["sat", "mon"] }] });
      layout[`yaxis${id}`] = axis({ domain: [bottom + gap, top - 0.01], anchor: `x${id}`, tickformat: p.tick,
        title: { text: p.unit ? `${p.label}<br><span style="font-size:10px">${p.unit}</span>` : p.label, standoff: 4, font: { size: 11 } } });
      for (const e of expiries) {
        const pts = seriesOf(rows, e).filter((r) => r[p.key] != null);
        const color = colorOf(e);
        data.push({
          type: "scatter", mode: "lines+markers", xaxis: `x${id}`, yaxis: `y${id}`,
          x: pts.map((r) => r.snapshot_ts), y: pts.map((r) => r[p.key]! * p.scale),
          customdata: pts.map((r) => [r.fit_status ?? "not fitted", r.T]),
          line: { color, width: 1.4 },
          marker: { color, size: 5, line: { color, width: 1.3 },
            symbol: pts.map((r) => (p.key === "forward" || (isGood(r) && r.smile_quality_flag !== "miss") ? "circle" : "circle-open")) },
          hovertemplate: `%{x|%Y-%m-%d %H:%M} · T %{customdata[1]:.3f}<br>${p.label} %{y:${p.hover}}<br>%{customdata[0]}<extra>${e}</extra>`,
        });
      }
    });
    return { data, layout, height: n * ROW_PX + 44 };
  }, [rows, expiries, colorOf]);
  return (
    <div className="panel" title="Each line is one expiry. Hollow points: the fit failed or missed some quotes. Weekends are squeezed out.">
      <div className="panel-head">Forward and smile params vs snapshot time</div>
      <div className="chart-box"><Plot data={fig.data} layout={fig.layout} height={fig.height} /></div>
    </div>
  );
}

// ---- params against the forward ----

const sig = (v: number) => v.toPrecision(3);   // β spans σ atm (vol pts) and raw skew / κ, so 3 significant digits
const fmtB = (f: Fit) => (f.beta == null ? "—" : `${f.beta >= 0 ? "+" : ""}${sig(f.beta)}`);
const fmtR = (f: Fit) => (f.rho == null ? "—" : f.rho.toFixed(2));

function FwdCharts({ rows, expiries, colorOf, mode, withFailed }: {
  rows: ParamHistoryRow[]; expiries: string[]; colorOf: (e: string) => string; mode: FwdMode; withFailed: boolean;
}) {
  const stats = useMemo(() => expiries.map((e) => {
    const s = seriesOf(rows, e);
    return { e, fits: HIST_PARAMS.map((p) => { const pts = fwdPoints(s, p.key, mode, withFailed); return { pts, fit: ols(pts) }; }) };
  }), [rows, expiries, mode, withFailed]);

  const fig = useMemo(() => {
    const layout: Record<string, unknown> = { margin: { l: 56, r: 12, t: 26, b: 44 }, showlegend: false };
    const data: unknown[] = [];
    const annotations: unknown[] = [];
    const xTitle = mode === "levels" ? "forward (log scale)" : "Δ ln F between snapshots (%)";
    HIST_PARAMS.forEach((p, c) => {
      const id = c === 0 ? "" : String(c + 1);
      const col = c % 2, row = Math.floor(c / 2);
      const dx: [number, number] = col ? [0.54, 1] : [0, 0.46];
      const dy: [number, number] = row ? [0, 0.4] : [0.58, 0.98];
      layout[`xaxis${id}`] = axis({ domain: dx, anchor: `y${id}`, type: mode === "levels" ? "log" : "linear",
        title: { text: xTitle, standoff: 2, font: { size: 11 } }, tickformat: mode === "levels" ? ",.4~r" : ".2f" });
      layout[`yaxis${id}`] = axis({ domain: dy, anchor: `x${id}`, tickformat: p.tick,
        title: { text: mode === "levels" ? p.unit : `Δ ${p.unit}`, standoff: 4, font: { size: 10.5 } } });
      annotations.push({ text: p.label, xref: "paper", yref: "paper", x: (dx[0] + dx[1]) / 2, y: dy[1], yanchor: "bottom", showarrow: false, font: { size: 12, color: "#c3c2b7" } });
      for (const s of stats) {
        const { pts, fit } = s.fits[c];
        const color = colorOf(s.e);
        const toX = (x: number) => (mode === "levels" ? Math.exp(x / 100) : x);
        data.push({
          type: "scatter", mode: "markers", xaxis: `x${id}`, yaxis: `y${id}`,
          x: pts.map((q) => toX(q.x)), y: pts.map((q) => q.y),
          customdata: pts.map((q) => (q.ts0 ? `${fmtTs(q.ts0).slice(5, 16)} → ${fmtTs(q.ts).slice(5, 16)}` : fmtTs(q.ts).slice(0, 16))),
          marker: { color, size: 6, opacity: 0.8 },
          hovertemplate: `%{customdata}<br>${mode === "levels" ? "F %{x:,.4f}" : "Δ ln F %{x:+.3f}%"}<br>${p.label} %{y:${p.hover}}<extra>${s.e}</extra>`,
        });
        if (fit.beta != null && pts.length) {
          const xs = pts.map((q) => q.x), lo = Math.min(...xs), hi = Math.max(...xs);
          data.push({
            type: "scatter", mode: "lines", xaxis: `x${id}`, yaxis: `y${id}`, hoverinfo: "skip",
            x: [toX(lo), toX(hi)], y: [fit.alpha! + fit.beta * lo, fit.alpha! + fit.beta * hi],
            line: { color, width: 1.6, dash: "dot" },
          });
        }
      }
    });
    layout.annotations = annotations;
    return { data, layout };
  }, [stats, mode, colorOf]);

  return (
    <div className="plots-layout fwd-layout">
      <div className="panel" title="Dotted lines: least-squares fit of the param on 100·ln F.">
        <div className="panel-head">Smile params vs forward · {mode === "levels" ? "levels" : "snapshot-to-snapshot changes"}</div>
        <div className="chart-box"><Plot data={fig.data} layout={fig.layout} height={620} /></div>
      </div>
      <div className="panel">
        <div className="panel-head" title={mode === "levels"
          ? "β: slope of the param on 100·ln F, i.e. change in the param per +1% in the forward. ρ: correlation of the param with ln F."
          : "β: slope of the param's change on the forward's log change (%), i.e. change per +1% move. ρ: correlation of the changes."}>
          <span className="no-caps">β and ρ</span> <span className="muted">ⓘ</span>
        </div>
        <div className="note" style={{ margin: 0, padding: "8px 12px 0" }}>β per +1% forward{mode === "changes" ? " move" : ""}: σ atm in vol pts, skew and κ in their own units; ± one standard error.</div>
        {HIST_PARAMS.map((p, c) => (
          <table key={p.key} className="stats-table">
            <thead>
              <tr><th>{p.label}</th><th>β</th><th>ρ</th><th>n</th></tr>
            </thead>
            <tbody>
              {stats.map((s) => {
                const f = s.fits[c].fit;
                return (
                  <tr key={s.e}>
                    <td className="mono"><i className="swatch-dot" style={{ background: colorOf(s.e) }} />{s.e}</td>
                    <td className="mono" title={f.se != null ? `± ${sig(f.se)}` : undefined}>
                      {fmtB(f)}{f.se != null && <span className="muted sub"> ±{sig(f.se)}</span>}
                    </td>
                    <td className={`mono${f.rho != null && Math.abs(f.rho) < 0.3 ? " weak" : ""}`}>{fmtR(f)}</td>
                    <td className="mono muted">{f.n}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        ))}
      </div>
    </div>
  );
}

// ---- actual vs predicted change (smile dynamics) ----

const groupOf = (names: NameOut[], name: string) => names.find((n) => n.name === name)?.group_name ?? null;
const fmtS = (v: number | null, d = 2) => (v == null ? "—" : v.toFixed(d));

function PredCharts({ rows, expiries, colorOf, mark, withFailed }: {
  rows: ParamHistoryRow[]; expiries: string[]; colorOf: (e: string) => string; mark: DynamicsMark; withFailed: boolean;
}) {
  const moves = useMemo(() => snapshotMoves(rows), [rows]);
  const stats = useMemo(() => expiries.map((e) => {
    const s = seriesOf(rows, e);
    return { e, fits: HIST_PARAMS.map((p) => { const pts = predPoints(s, p.key, moves, mark, withFailed); return { pts, fit: predFit(pts) }; }) };
  }), [rows, expiries, moves, mark, withFailed]);
  const pooled: PredFit[] = useMemo(() => HIST_PARAMS.map((_, c) => predFit(stats.flatMap((s) => s.fits[c].pts))), [stats]);
  const fitW = useMemo(() => [...new Set(rows.filter((r) => r.fit_status).map((r) => r.smile_w ?? 0))], [rows]);

  const fig = useMemo(() => {
    const layout: Record<string, unknown> = { margin: { l: 60, r: 12, t: 26, b: 44 }, showlegend: false };
    const data: unknown[] = [], annotations: unknown[] = [], shapes: unknown[] = [];
    HIST_PARAMS.forEach((p, c) => {
      const id = c === 0 ? "" : String(c + 1);
      const dx: [number, number] = c % 2 ? [0.54, 1] : [0, 0.46];
      const dy: [number, number] = c < 2 ? [0.58, 0.98] : [0, 0.4];
      layout[`xaxis${id}`] = axis({ domain: dx, anchor: `y${id}`, tickformat: p.tick, title: { text: `predicted Δ ${p.label}`, standoff: 2, font: { size: 11 } } });
      layout[`yaxis${id}`] = axis({ domain: dy, anchor: `x${id}`, tickformat: p.tick, title: { text: `actual Δ (${p.unit})`, standoff: 4, font: { size: 10.5 } } });
      annotations.push({ text: p.label, xref: "paper", yref: "paper", x: (dx[0] + dx[1]) / 2, y: dy[1], yanchor: "bottom", showarrow: false, font: { size: 12, color: "#c3c2b7" } });
      const all = stats.flatMap((s) => s.fits[c].pts);
      if (all.length) {
        const lim = Math.max(...all.map((q) => Math.max(Math.abs(q.x), Math.abs(q.y)))) || 1;
        shapes.push({ type: "line", xref: `x${id}`, yref: `y${id}`, x0: -lim, y0: -lim, x1: lim, y1: lim, line: { color: "#898781", width: 1, dash: "dot" } });
      }
      for (const s of stats) {
        const { pts } = s.fits[c];
        data.push({
          type: "scatter", mode: "markers", xaxis: `x${id}`, yaxis: `y${id}`, x: pts.map((q) => q.x), y: pts.map((q) => q.y),
          customdata: pts.map((q) => `${fmtTs(q.ts0).slice(5, 16)} → ${fmtTs(q.ts).slice(5, 16)}`),
          marker: { color: colorOf(s.e), size: 6, opacity: 0.8 },
          hovertemplate: `%{customdata}<br>predicted %{x:${p.hover}}<br>actual %{y:${p.hover}}<extra>${s.e}</extra>`,
        });
      }
    });
    return { data, layout: { ...layout, annotations, shapes } };
  }, [stats, colorOf]);

  const markW = mark.smile_w ?? 0;
  const mismatch = fitW.some((w) => Math.abs(w - markW) > 1e-9);
  return (
    <>
      {mismatch && <div className="note">These coefficients were estimated on fits with w = {markW}; fits in this window have w = {fitW.join(", ")}. Re-estimate after refitting history.</div>}
      <div className="plots-layout fwd-layout">
        <div className="panel" title="Each point is one expiry between two consecutive snapshots. On the dotted line the model predicted the move exactly; at the origin the parameter did not move.">
          <div className="panel-head">Actual vs predicted change · {mark.group_name} coefficients</div>
          <div className="chart-box"><Plot data={fig.data} layout={fig.layout} height={620} /></div>
        </div>
        <div className="panel">
          <div className="panel-head" title="slope: actual on predicted through the origin (1 = calibrated). ρ: correlation. skill: 1 − MAE(model) / MAE(no change); 0 = no better than sticky delta.">
            <span className="no-caps">Fit of the prediction</span> <span className="muted">ⓘ</span>
          </div>
          <div className="note" style={{ margin: 0, padding: "8px 12px 0" }}>
            λa {fmtS(mark.lam_a)} · δa {fmtS(mark.del_a, 3)} · λs {fmtS(mark.lam_s)} · νc {fmtS(mark.nu_c, 4)} · νp {fmtS(mark.nu_p, 4)}
          </div>
          {HIST_PARAMS.map((p, c) => (
            <table key={p.key} className="stats-table">
              <thead><tr><th>{p.label}</th><th>slope</th><th>ρ</th><th>skill</th><th>n</th></tr></thead>
              <tbody>
                {stats.map((s) => {
                  const f = s.fits[c].fit;
                  return (
                    <tr key={s.e}>
                      <td className="mono"><i className="swatch-dot" style={{ background: colorOf(s.e) }} />{s.e}</td>
                      <td className="mono">{fmtS(f.slope)}</td><td className="mono">{fmtS(f.rho)}</td>
                      <td className={`mono${f.skill != null && f.skill <= 0 ? " weak" : ""}`}>{fmtS(f.skill)}</td>
                      <td className="mono muted">{f.n}</td>
                    </tr>
                  );
                })}
                <tr><td>all shown</td><td className="mono">{fmtS(pooled[c].slope)}</td><td className="mono">{fmtS(pooled[c].rho)}</td>
                  <td className="mono">{fmtS(pooled[c].skill)}</td><td className="mono muted">{pooled[c].n}</td></tr>
              </tbody>
            </table>
          ))}
        </div>
      </div>
    </>
  );
}
