import { type ReactNode, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { fmtTs } from "../lib/format";
import {
  type Fit, type FwdMode, HIST_PARAMS, type TimeWindow, WINDOW_PRESETS, type WindowPreset,
  defaultExpiries, expiriesOf, fwdPoints, isGood, ols, seriesOf, windowBounds,
} from "../lib/paramHistory";
import type { NameOut, ParamHistoryRow } from "../types";
import { Plot, SERIES_COLORS, axis } from "./Plot";
import { Seg } from "./Seg";

export type HistoryMode = "time" | "fwd";

interface Props {
  mode: HistoryMode;               // params against snapshot time, or against the forward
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

  useEffect(() => {
    if (names.length && !names.some((n) => n.name === name)) setName(names[0].name);
  }, [names, name]);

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
        {mode === "fwd" && (
          <label className="check-field" title="Failed fits still store their last params; by default they are left out of the regression.">
            <input type="checkbox" checked={withFailed} onChange={(e) => setWithFailed(e.target.checked)} /> Include failed fits
          </label>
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
      {rows && shown.length > 0 && (mode === "time"
        ? <TimeCharts rows={rows} expiries={shown} colorOf={colorOf} />
        : <FwdCharts rows={rows} expiries={shown} colorOf={colorOf} mode={fwdMode} withFailed={withFailed} />)}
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
