import { useEffect, useState } from "react";
import { api } from "../api";
import { fmtTs } from "../lib/format";
import type { CoupledName, CoupledSurface } from "../types";
import { CoupledSurfaceView } from "./CoupledSurfaceView";

/** One fund's past runs, newest first, and the surface of the one picked. A new run is shown as it lands. */
export function CoupledRuns({ f }: { f: CoupledName }) {
  const newest = f.runs[0] ? `${f.runs[0].run} ${f.runs[0].modified}` : "";
  const [run, setRun] = useState("");
  const [surf, setSurf] = useState<CoupledSurface | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { setRun(newest.split(" ")[0]); }, [newest]);
  useEffect(() => {
    if (!run) return;
    let on = true;
    setSurf(null); setError("");
    api.coupledSurface(f.name, run).then((s) => on && setSurf(s), (e) => on && setError((e as Error).message));
    return () => { on = false; };
  }, [f.name, run, newest]);
  return (
    <>
      <div className="panel">
        <div className="names-bar">
          <span className="panel-title">Runs</span>
          {f.runs.length > 0 ? (
            <select aria-label="Run" value={run} onChange={(e) => setRun(e.target.value)}>
              {f.runs.map((r) => <option key={r.run} value={r.run}>{fmtTs(r.modified).slice(0, 16)}{r.run.endsWith("_preview") ? " · preview" : ""}</option>)}
            </select>
          ) : <span className="muted">None yet.</span>}
          {surf && <span className="muted">
            {surf.close_date ? `From the ${surf.close_date} close` : "From the parent's snapshot"}, on {surf.parent}&apos;s fit of {fmtTs(surf.snapshot_ts).slice(0, 16)}
            {surf.written ? `, stored at ${fmtTs(surf.stored_ts ?? surf.snapshot_ts).slice(0, 16)}` : ", not stored"}
            {" · "}{surf.n_paths.toLocaleString()} paths, {surf.n_nodes} dates</span>}
          {error && <span className="error-text coupled-msg">{error}</span>}
        </div>
        {surf && surf.assumptions.length > 0 && <ul className="note gpiq-assumptions">{surf.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>}
      </div>
      {surf && <CoupledSurfaceView key={`${f.name}/${run}`} s={surf} />}
    </>
  );
}
