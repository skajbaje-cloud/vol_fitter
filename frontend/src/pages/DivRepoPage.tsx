import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { DivRepoEditor } from "../components/DivRepoEditor";
import { fmtNum, fmtTs } from "../lib/format";
import { pricedAmerican } from "../lib/names";
import type { DivRepoForward, NameOut } from "../types";

const bp = (v: number | null) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(1)}`);

/** Div repo: the discount curve of a name's currency, its repo curve and its dividends, and the forwards they give
 *  at a snapshot's own spot next to the implied ones. Whether fits use them is the name's Forward switch (Underlyings). */
export function DivRepoPage({ names }: { names: NameOut[] }) {
  const [name, setName] = useState(names[0]?.name ?? "");
  const [snaps, setSnaps] = useState<string[]>([]);
  const [snap, setSnap] = useState("");
  const [fwd, setFwd] = useState<DivRepoForward | null>(null);
  const [error, setError] = useState("");
  const rec = names.find((n) => n.name === name);

  useEffect(() => {
    if (!name) return;
    setSnaps([]); setSnap(""); setFwd(null); setError("");
    api.snapshots(name).then((s) => { setSnaps(s); setSnap(s[0] ?? ""); }, (e: Error) => setError(e.message));
  }, [name]);

  const loadForward = useCallback(() => {
    if (!name) return;
    api.divRepoForward(name, snap || undefined).then(setFwd, (e: Error) => setError(e.message));
  }, [name, snap]);
  useEffect(() => { loadForward(); }, [loadForward]);
  const saved = useCallback(() => { api.forgetSmiles(); loadForward(); }, [loadForward]);

  return (
    <div className="side-stack">
      <div className="panel">
        <div className="names-bar">
          <select aria-label="Name" value={name} onChange={(e) => setName(e.target.value)}>
            {names.map((n) => <option key={n.name} value={n.name}>{n.name}</option>)}
          </select>
          {snaps.length > 0 && (
            <select aria-label="Snapshot" value={snap} onChange={(e) => setSnap(e.target.value)}>
              {snaps.map((s) => <option key={s} value={s}>{fmtTs(s).slice(0, 16)}</option>)}
            </select>
          )}
          {rec && <span className="muted">currency <b className="mono">{rec.currency ?? "not set"}</b> · fits use the{" "}
            <b>{pricedAmerican(rec) ? "American" : rec.forward_source === "div_repo" ? "div repo" : "implied"}</b> forward (switch it in Underlyings)</span>}
        </div>
        <div className="note">
          Drift b(t) = r(t) + repo(t). F(T) = S·e<sup>b(T)T</sup> − Σ D<sub>i</sub>·e<sup>b(T)T − b(t<sub>i</sub>)t<sub>i</sub></sup> over
          ex-dates after the snapshot's date and up to T, with S the snapshot's own spot. DF(T) = e<sup>−r(T)T</sup>.
          Calendar time, ACT/365. Rates continuously compounded; curves linear between points, flat beyond them.
          A snapshot uses the newest version of each in force on its date. No repo stored = zero, no dividends = none.
        </div>
        {error && <div className="error-text">{error}</div>}
      </div>

      {fwd && (
        <div className="panel">
          <div className="names-bar">
            <span className="panel-head">Forwards</span>
            <span className="muted">{fwd.snapshot_ts ? `@ ${fmtTs(fwd.snapshot_ts).slice(0, 16)} · spot ${fmtNum(fwd.spot, 2)}` : ""}
              {fwd.versions.discount ? ` · versions: discount ${fwd.versions.discount}, repo ${fwd.versions.repo ?? "none"}, divs ${fwd.versions.divs ?? "none"}` : ""}</span>
            {fwd.error && <span className="warn-text">{fwd.error}</span>}
          </div>
          <table className="data-table">
            <thead><tr><th>Expiry</th><th>T (bus.)</th><th>τ (ACT/365)</th><th>Implied F</th><th>Div repo F</th><th>Diff (bp)</th>
              <th>Implied DF</th><th>Div repo DF</th></tr></thead>
            <tbody>
              {fwd.rows.map((r) => (
                <tr key={r.expiry}>
                  <td className="mono">{r.expiry}</td><td className="mono">{fmtNum(r.T, 4)}</td><td className="mono">{fmtNum(r.tau, 4)}</td>
                  <td className="mono">{fmtNum(r.implied_forward, 2)}</td><td className="mono">{fmtNum(r.div_repo_forward, 2)}</td>
                  <td className="mono">{bp(r.diff_bp)}</td>
                  <td className="mono">{fmtNum(r.implied_discount_factor, 5)}</td><td className="mono">{fmtNum(r.div_repo_discount_factor, 5)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {fwd.rows.length === 0 && <div className="muted empty">No snapshot yet: the forwards show once the name is snapped.</div>}
        </div>
      )}

      {rec?.currency ? (
        <DivRepoEditor key={`d/${rec.currency}`} kind="discount" keyName={rec.currency} title={`Discount curve · ${rec.currency}`}
          hint={`Zero rates r(t), % continuously compounded, by tenor. Shared by every ${rec.currency} name.`} onSaved={saved} />
      ) : rec && <div className="panel"><div className="muted empty">Set {rec.name}'s currency in Underlyings to pick its discount curve.</div></div>}
      {rec && (
        <>
          <DivRepoEditor key={`r/${rec.name}`} kind="repo" keyName={rec.name} title={`Repo · ${rec.name}`}
            hint="Financing over the discount rate, % continuously compounded, by tenor." onSaved={saved} />
          <DivRepoEditor key={`v/${rec.name}`} kind="divs" keyName={rec.name} title={`Dividends · ${rec.name}`}
            hint={`Cash per share in ${rec.currency ?? "its currency"}, by ex-date; add "projected" to an estimate.`} onSaved={saved} />
        </>
      )}
    </div>
  );
}
