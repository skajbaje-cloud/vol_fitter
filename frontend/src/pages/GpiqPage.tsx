import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { Plot, SERIES_COLORS, axis } from "../components/Plot";
import { Seg, X_OPTIONS } from "../components/Seg";
import { fmtTs } from "../lib/format";
import { X_LABELS } from "../lib/smile";
import { normCdf } from "../lib/zquad";
import type { GpiqSurface, ReportOut, SmileCurve } from "../types";

type GpiqX = "delta" | "z" | "moneyness";
const AXES = X_OPTIONS.filter((o) => o.value !== "strike") as { value: GpiqX; label: string }[];

/** Chart x as on the other tabs: 1 − call Δ (puts left), −z = Φ⁻¹(1 − call Δ), or K / F. */
function xOf(c: SmileCurve, mode: GpiqX): number[] {
  if (mode === "delta") return c.z.map((z) => 1 - normCdf(z));
  if (mode === "z") return c.z.map((z) => -z);
  return c.k.map((k) => Math.exp(k));
}

/** The model's NDX ATM vol: its smile at z = 0, interpolated. */
function atmOf(c: SmileCurve | null): number | null {
  if (!c || c.z.length < 2) return null;
  const pts = c.z.map((z, i) => [z, c.vol[i]]).sort((a, b) => a[0] - b[0]);
  for (let i = 1; i < pts.length; i++) {
    const [z0, v0] = pts[i - 1], [z1, v1] = pts[i];
    if (z0 <= 0 && z1 >= 0) return v0 + ((0 - z0) / (z1 - z0)) * (v1 - v0);
  }
  return null;
}

const GPIQ = SERIES_COLORS[0];
const NDX = "#c3c2b7";
const pct = (v: number, d = 1) => (100 * v).toFixed(d);
const PARAMS = [
  { i: 1, label: "skew", d: 4 },
  { i: 2, label: "κ put", d: 4 },
  { i: 3, label: "κ call", d: 4 },
];

/** GPIQ vol surface from scripts/gpiq_test_run.py: GPIQ smiles against NDX's per expiry, the ATM term structure,
 *  and the fitted parameters side by side. */
export function GpiqPage() {
  const [runs, setRuns] = useState<ReportOut[] | null>(null);
  const [run, setRun] = useState("");
  const [surf, setSurf] = useState<GpiqSurface | null>(null);
  const [expiry, setExpiry] = useState("");
  const [xMode, setXMode] = useState<GpiqX>("delta");
  const [error, setError] = useState("");

  const load = useCallback(() => {
    setError("");
    api.gpiqRuns().then((r) => {
      setRuns(r);
      setRun((cur) => (r.some((x) => x.run === cur) ? cur : r[0]?.run ?? ""));
    }, (e: Error) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  useEffect(() => {
    if (!run) return;
    setSurf(null);
    api.gpiqSurface(run).then((s) => {
      setSurf(s);
      setExpiry((cur) => (s.expiries.some((e) => e.expiry === cur) ? cur : s.expiries[0]?.expiry ?? ""));
    }, (e: Error) => setError(e.message));
  }, [run, runs]);

  const ex = surf?.expiries.find((e) => e.expiry === expiry);
  const smile = useMemo(() => {
    if (!ex) return null;
    const v = (c: SmileCurve) => c.vol.map((x) => 100 * x);
    const kf = (c: SmileCurve) => c.k.map((k) => Math.exp(k));
    const tip = "x %{x:.3f} · K/F %{customdata:.3f}<br>vol %{y:.2f}%<extra>%{fullData.name}</extra>";
    const trace = (c: SmileCurve, extra: Record<string, unknown>) =>
      ({ x: xOf(c, xMode), y: v(c), customdata: kf(c), hovertemplate: tip, ...extra });
    const data = [
      trace(ex.ndx_curve, { name: "NDX market (vol_fitter fit)", mode: "lines", line: { color: NDX, width: 2 } }),
      ...(ex.ndx_model ? [trace(ex.ndx_model, { name: "NDX model (coupling paths)", mode: "lines",
        line: { color: NDX, width: 2, dash: "dash" } })] : []),
      trace(ex.gpiq_curve, { name: "GPIQ (smile fitted to simulation)", mode: "lines", line: { color: GPIQ, width: 2 } }),
      trace(ex.points, { name: "GPIQ, simulated prices", mode: "markers",
        marker: { color: GPIQ, size: 6, opacity: 0.55, line: { color: "#1a1a19", width: 1 } } }),
    ];
    const xs = xOf(ex.ndx_curve, xMode);
    return {
      data,
      layout: {
        margin: { l: 54, r: 12, t: 34, b: 44 },
        xaxis: axis({ title: { text: X_LABELS[xMode], font: { size: 11 } }, range: [Math.min(...xs), Math.max(...xs)] }),
        yaxis: axis({ title: { text: "implied vol, %", font: { size: 11 } } }),
        legend: { orientation: "h", x: 0, y: 1.1, yanchor: "bottom", font: { size: 11 } },
      },
    };
  }, [ex, xMode]);

  const term = useMemo(() => {
    if (!surf) return null;
    const T = surf.expiries.map((e) => e.T);
    const names = surf.expiries.map((e) => e.expiry);
    const tip = "%{customdata}<br>ATM %{y:.2f}%<extra>%{fullData.name}</extra>";
    return {
      data: [
        { x: T, y: surf.expiries.map((e) => 100 * e.ndx_params[0]), customdata: names, name: "NDX", mode: "lines+markers",
          line: { color: NDX, width: 2 }, marker: { size: 8 }, hovertemplate: tip },
        { x: T, y: surf.expiries.map((e) => { const a = atmOf(e.ndx_model); return a == null ? null : 100 * a; }), customdata: names,
          name: "NDX model", mode: "lines+markers", line: { color: NDX, width: 2, dash: "dash" }, marker: { size: 6 }, hovertemplate: tip },
        { x: T, y: surf.expiries.map((e) => 100 * e.gpiq_params[0]), customdata: names, name: "GPIQ", mode: "lines+markers",
          line: { color: GPIQ, width: 2 }, marker: { size: 8 }, hovertemplate: tip },
      ],
      layout: {
        margin: { l: 46, r: 10, t: 30, b: 40 },
        xaxis: axis({ title: { text: "T (business years)", font: { size: 11 } } }),
        yaxis: axis({ title: { text: "ATM vol, %", font: { size: 11 } } }),
        legend: { orientation: "h", x: 0, y: 1.04, yanchor: "bottom", font: { size: 11 } },
      },
    };
  }, [surf]);

  const current = runs?.find((r) => r.run === run);
  return (
    <div className="side-stack">
      <div className="panel">
        <div className="names-bar">
          {runs && runs.length > 1 ? (
            <select aria-label="GPIQ run" value={run} onChange={(e) => setRun(e.target.value)}>
              {runs.map((r) => <option key={r.run} value={r.run}>{r.run}</option>)}
            </select>
          ) : <span className="mono">{run}</span>}
          <span className="muted">{current ? `written ${fmtTs(current.modified).slice(0, 16)}` : runs ? "" : "Loading…"}</span>
          {surf && <span className="muted mono">NAV₀ {surf.nav0.toFixed(1)} · NDX spot {surf.spot.toFixed(1)}</span>}
          <span className="spacer" />
          {error && <span className="error-text">{error}</span>}
          <button type="button" className="btn-secondary" onClick={load}>Refresh</button>
        </div>
        {runs?.length === 0 && <div className="muted empty">No GPIQ run yet. Run scripts/gpiq_test_run.py; it writes out/gpiq/&lt;run&gt;/.</div>}
        {surf && surf.assumptions.length > 0 && (
          <ul className="note gpiq-assumptions">{surf.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
        )}
      </div>

      {surf && (
        <div className="plots-layout gpiq-layout">
          <div className="panel">
            <div className="names-bar">
              <Seg label="Expiry" value={expiry} onChange={setExpiry}
                options={surf.expiries.map((e) => ({ value: e.expiry, label: e.expiry.slice(2) }))} />
              <Seg label="x axis" value={xMode} onChange={setXMode} options={AXES} />
              {ex && <span className="muted mono">T {ex.T.toFixed(3)} · smile width {ex.w}</span>}
            </div>
            {smile && <div className="chart-box"><Plot data={smile.data} layout={smile.layout} height={440} /></div>}
          </div>
          <div className="panel">
            <div className="panel-head">ATM term structure</div>
            {term && <div className="chart-box"><Plot data={term.data} layout={term.layout} height={300} /></div>}
          </div>
        </div>
      )}

      {surf && (
        <div className="panel">
          <div className="panel-head">Smile parameters: GPIQ (fitted to the simulation) vs NDX</div>
          <div className="table-scroll">
            <table className="stats-table gpiq-table">
              <thead>
                <tr>
                  <th>expiry</th><th>T</th><th>ATM GPIQ</th><th>ATM NDX</th><th>diff</th>
                  {PARAMS.map((p) => <th key={p.label}>{p.label} GPIQ</th>)}
                  {PARAMS.map((p) => <th key={p.label}>{p.label} NDX</th>)}
                  <th title="RMS of vol_fitter's smile against the simulated GPIQ vols, |z| ≤ 2.5">fit RMS</th>
                  <th title="Mean simulated GPIQ price against today's NAV grown at the discount rate less the fee">fwd check</th>
                </tr>
              </thead>
              <tbody>
                {surf.expiries.map((e) => (
                  <tr key={e.expiry} className={e.expiry === expiry ? "sel-row" : undefined} onClick={() => setExpiry(e.expiry)}>
                    <td className="mono">{e.expiry}</td>
                    <td className="mono">{e.T.toFixed(3)}</td>
                    <td className="mono">{pct(e.gpiq_params[0])}%</td>
                    <td className="mono">{pct(e.ndx_params[0])}%</td>
                    <td className="mono">{pct(e.gpiq_params[0] - e.ndx_params[0])}</td>
                    {PARAMS.map((p) => <td key={p.label} className="mono">{e.gpiq_params[p.i].toFixed(p.d)}</td>)}
                    {PARAMS.map((p) => <td key={p.label} className="mono">{e.ndx_params[p.i].toFixed(p.d)}</td>)}
                    <td className="mono">{e.gpiq_fit_rmse_pts == null ? "—" : `${e.gpiq_fit_rmse_pts.toFixed(2)} pts`}</td>
                    <td className="mono">{e.forward_check == null ? "—" : `${pct(e.forward_check, 2)}%`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
