import { useMemo, useState } from "react";
import { Plot, SERIES_COLORS, axis } from "./Plot";
import { Seg, X_OPTIONS } from "./Seg";
import { X_LABELS } from "../lib/smile";
import { normCdf } from "../lib/zquad";
import type { CoupledSurface, SmileCurve } from "../types";

type CX = "delta" | "z" | "moneyness";
const AXES = X_OPTIONS.filter((o) => o.value !== "strike") as { value: CX; label: string }[];
const CHILD = SERIES_COLORS[0];
const PARENT = "#c3c2b7";
const pct = (v: number, d = 1) => (100 * v).toFixed(d);
const PARAMS = [{ i: 1, label: "skew" }, { i: 2, label: "κ put" }, { i: 3, label: "κ call" }];

/** Chart x as on the other tabs: 1 − call Δ (puts left), −z = Φ⁻¹(1 − call Δ), or K / F. */
function xOf(c: SmileCurve, mode: CX): number[] {
  if (mode === "delta") return c.z.map((z) => 1 - normCdf(z));
  if (mode === "z") return c.z.map((z) => -z);
  return c.k.map((k) => Math.exp(k));
}

function atmOf(c: SmileCurve | null): number | null {
  if (!c || c.z.length < 2) return null;
  const pts = c.z.map((z, i) => [z, c.vol[i]]).sort((a, b) => a[0] - b[0]);
  for (let i = 1; i < pts.length; i++) {
    const [z0, v0] = pts[i - 1], [z1, v1] = pts[i];
    if (z0 <= 0 && z1 >= 0) return v0 + ((0 - z0) / (z1 - z0)) * (v1 - v0);
  }
  return null;
}

const LOG_COLS: { key: string; label: string; title: string }[] = [
  { key: "settled_pct", label: "settled", title: "Calls settled that day, % of the holding (negative: paid out)" },
  { key: "traded_pct", label: "traded", title: "Notional bought (+) or sold (−), % of the holding" },
  { key: "premium_pct", label: "premium", title: "Premium received, % of the holding" },
  { key: "distributed_pct", label: "paid out", title: "Dividends paid that day, % of the holding" },
  { key: "units_mean", label: "units", title: "Index units per share, path mean" },
  { key: "live", label: "live", title: "Calls open after the day" },
];

/** One coupled run: the name's smiles against its parent's, the ATM term structure, the parameters, the book and
 *  the trade log, as the GPIQ tab shows its test run. */
export function CoupledSurfaceView({ s }: { s: CoupledSurface }) {
  const onOwn = !!s.on_snapshot_ts;
  const [expiry, setExpiry] = useState(s.expiries[0]?.expiry ?? "");
  const [xMode, setXMode] = useState<CX>("delta");
  const ex = s.expiries.find((e) => e.expiry === expiry) ?? s.expiries[0];

  const smile = useMemo(() => {
    if (!ex) return null;
    const tip = "x %{x:.3f} · K/F %{customdata:.3f}<br>vol %{y:.2f}%<extra>%{fullData.name}</extra>";
    const trace = (c: SmileCurve, extra: Record<string, unknown>) => ({
      x: xOf(c, xMode), y: c.vol.map((v) => 100 * v), customdata: c.k.map((k) => Math.exp(k)), hovertemplate: tip, ...extra,
    });
    const xs = xOf(ex.parent_curve, xMode);
    return {
      data: [
        trace(ex.parent_curve, { name: `${s.parent} market (vol_fitter fit)`, mode: "lines", line: { color: PARENT, width: 2 } }),
        ...(ex.parent_model ? [trace(ex.parent_model, { name: `${s.parent} model (coupling paths)`, mode: "lines",
          line: { color: PARENT, width: 2, dash: "dash" } })] : []),
        trace(ex.curve, { name: `${s.name} (smile fitted to simulation)`, mode: "lines", line: { color: CHILD, width: 2 } }),
        trace(ex.points, { name: `${s.name}, simulated prices`, mode: "markers",
          marker: { color: CHILD, size: 6, opacity: 0.55, line: { color: "#1a1a19", width: 1 } } }),
      ],
      layout: {
        margin: { l: 54, r: 12, t: 34, b: 44 },
        xaxis: axis({ title: { text: X_LABELS[xMode], font: { size: 11 } }, range: [Math.min(...xs), Math.max(...xs)] }),
        yaxis: axis({ title: { text: "implied vol, %", font: { size: 11 } } }),
        legend: { orientation: "h", x: 0, y: 1.1, yanchor: "bottom", font: { size: 11 } },
      },
    };
  }, [ex, xMode, s.name, s.parent]);

  const term = useMemo(() => {
    const T = s.expiries.map((e) => e.T), names = s.expiries.map((e) => e.expiry);
    const tip = "%{customdata}<br>ATM %{y:.2f}%<extra>%{fullData.name}</extra>";
    const line = (name: string, y: (number | null)[], color: string, dash?: string) =>
      ({ x: T, y, customdata: names, name, mode: "lines+markers", line: { color, width: 2, dash }, marker: { size: 7 }, hovertemplate: tip });
    return {
      data: [
        line(s.parent, s.expiries.map((e) => 100 * e.parent_params[0]), PARENT),
        line(`${s.parent} model`, s.expiries.map((e) => { const a = atmOf(e.parent_model); return a == null ? null : 100 * a; }), PARENT, "dash"),
        line(s.name, s.expiries.map((e) => 100 * e.params[0]), CHILD),
      ],
      layout: {
        margin: { l: 46, r: 10, t: 30, b: 40 },
        xaxis: axis({ title: { text: "T (business years)", font: { size: 11 } } }),
        yaxis: axis({ title: { text: "ATM vol, %", font: { size: 11 } } }),
        legend: { orientation: "h", x: 0, y: 1.04, yanchor: "bottom", font: { size: 11 } },
      },
    };
  }, [s]);

  return (
    <>
      <div className="plots-layout gpiq-layout">
        <div className="panel">
          <div className="names-bar">
            <Seg label="Expiry" value={ex?.expiry ?? ""} onChange={setExpiry}
              options={s.expiries.map((e) => ({ value: e.expiry, label: e.expiry.slice(2) }))} />
            <Seg label="x axis" value={xMode} onChange={setXMode} options={AXES} />
            {ex && <span className="muted mono">T {ex.T.toFixed(3)} · smile width {ex.w}</span>}
          </div>
          {smile && <div className="chart-box"><Plot data={smile.data} layout={smile.layout} height={440} /></div>}
        </div>
        <div className="panel">
          <div className="panel-head">ATM term structure</div>
          <div className="chart-box"><Plot data={term.data} layout={term.layout} height={300} /></div>
        </div>
      </div>

      <div className="panel">
        <div className="panel-head">Smile parameters: {s.name} (fitted to the simulation) vs {s.parent}</div>
        <div className="table-scroll">
          <table className="stats-table gpiq-table">
            <thead>
              <tr>
                <th>expiry</th><th>T</th><th>ATM {s.name}</th><th>ATM {s.parent}</th><th>diff</th>
                {PARAMS.map((p) => <th key={p.label}>{p.label} {s.name}</th>)}
                {PARAMS.map((p) => <th key={p.label}>{p.label} {s.parent}</th>)}
                <th title="RMS of vol_fitter's smile against the simulated vols, |z| ≤ 2.5">fit RMS</th>
                <th>forward</th>
                <th title="Mean simulated NAV against the model's expected NAV: today's NAV grown as a holder of the index grows, less the fee and the dividends paid (0 up to simulation noise)">fwd check</th>
                {onOwn && <th title="The model's forward at the name's own spot (its forward ratio times that spot)">model F</th>}
                {onOwn && <th title="The div repo forward at the name's own spot, what its quotes and this surface are shown on">div repo F</th>}
                {onOwn && <th title="Model forward against the div repo's. Both pay the marked dividends; what's left is the parent's repo less the fee less the name's own repo, and the days between the two snapshots">model − div repo</th>}
              </tr>
            </thead>
            <tbody>
              {s.expiries.map((e) => (
                <tr key={e.expiry} className={e.expiry === ex?.expiry ? "sel-row" : undefined} onClick={() => setExpiry(e.expiry)}>
                  <td className="mono">{e.expiry}</td>
                  <td className="mono">{e.T.toFixed(3)}</td>
                  <td className="mono">{pct(e.params[0])}%</td>
                  <td className="mono">{pct(e.parent_params[0])}%</td>
                  <td className="mono">{pct(e.params[0] - e.parent_params[0])}</td>
                  {PARAMS.map((p) => <td key={p.label} className="mono">{e.params[p.i].toFixed(4)}</td>)}
                  {PARAMS.map((p) => <td key={p.label} className="mono">{e.parent_params[p.i].toFixed(4)}</td>)}
                  <td className="mono">{e.fit_rmse_pts.toFixed(2)} pts</td>
                  <td className="mono">{e.forward.toFixed(2)}</td>
                  <td className="mono">{pct(e.forward_check, 2)}%</td>
                  {onOwn && <td className="mono">{e.model_forward?.toFixed(2) ?? "—"}</td>}
                  {onOwn && <td className="mono">{e.div_repo_forward?.toFixed(2) ?? "—"}</td>}
                  {onOwn && <td className="mono">{e.model_forward && e.div_repo_forward
                    ? `${(1e4 * (e.model_forward / e.div_repo_forward - 1)).toFixed(1)} bp` : "—"}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="plots-layout gpiq-layout">
        <div className="panel">
          <div className="panel-head">Trade log (path means)</div>
          <div className="table-scroll coupled-log">
            <table className="stats-table">
              <thead><tr><th>date</th><th>trade</th>{LOG_COLS.map((c) => <th key={c.key} title={c.title}>{c.label}</th>)}</tr></thead>
              <tbody>
                {s.log.map((r) => (
                  <tr key={String(r.date)}>
                    <td className="mono">{String(r.date)}</td>
                    <td>{r.trade ? "✓" : ""}</td>
                    {LOG_COLS.map((c) => {
                      const v = r[c.key];
                      return <td key={c.key} className="mono">{typeof v === "number" ? (c.key === "live" ? v : `${v.toFixed(c.key === "units_mean" ? 4 : 2)}${c.key.endsWith("pct") ? "%" : ""}`) : ""}</td>;
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        <div className="panel">
          <div className="panel-head">Today's book</div>
          <table className="stats-table">
            <thead><tr><th>call</th><th>size</th><th>strike</th><th title="Per share, % of the parent's spot">value</th></tr></thead>
            <tbody>
              {s.start.map((c) => (
                <tr key={`${c.expiry}-${c.strike}`}>
                  <td className="mono">{c.expiry}</td>
                  <td className="mono">{pct(c.units, 2)}%</td>
                  <td className="mono">{c.strike_pct.toFixed(1)}%</td>
                  <td className="mono">{c.value_pct.toFixed(3)}%</td>
                </tr>
              ))}
              <tr><td className="mono">index</td><td className="mono">100%</td><td /><td className="mono">100%</td></tr>
            </tbody>
          </table>
          <div className="muted mono coupled-nav">NAV₀ {s.nav0.toFixed(2)} ({pct(s.nav0 / s.spot, 2)}% of {s.parent} {s.spot.toFixed(2)}){s.price !== s.nav0 ? ` · price ${s.price.toFixed(2)}` : ""}</div>
          <div className="muted mono coupled-nav">
            {s.parent} carry: {s.parent_carry === "div_repo" ? "its marked rates, repo and dividends" : "its implied forwards"}
            {" · "}{s.payouts?.length
              ? `dividends paid: ${s.payouts.map((p) => `${p.date.slice(5)} ${p.cash.toFixed(3)}`).join(", ")}`
              : "no dividends paid"}
          </div>
        </div>
      </div>
    </>
  );
}
