import { fmtNum, fmtTs } from "../lib/format";
import type { CoupledName, JobOut } from "../types";

interface Props {
  funds: CoupledName[];
  ticked: Set<string>;
  open: string;                                     // the fund whose details show below
  jobOf: (name: string) => JobOut | undefined;      // its newest run job
  onTick: (names: string[], on: boolean) => void;
  onOpen: (name: string) => void;
  onParentFit: (name: string, ts: string) => void;
}

export const isLive = (j?: JobOut | null) => !!j && (j.status === "queued" || j.status === "running");
const sold = (f: CoupledName) => f.calls.filter((c) => c.live && c.weight < 0).reduce((a, c) => a - c.weight, 0);

/** Is it running, held, or good to go, and why. */
function Status({ fund: f, job }: { fund: CoupledName; job?: JobOut }) {
  if (job && isLive(job)) return <span className={`pill ${job.status}`}><span className="led" />{job.status}</span>;
  const failed = job?.status === "failed" && f.holds.length === 0;
  const text = f.holds.length > 0 ? f.holds : failed ? [`Last run failed: ${job.error ?? "no reason given"}`] : f.notes;
  return (
    <>
      <span className={`pill ${f.holds.length > 0 ? "warn" : "done"}`}><span className="led" />{f.holds.length > 0 ? "on hold" : "ready"}</span>
      {text.map((t) => <div key={t} className={failed ? "error-text" : "coupled-why"}>{t}</div>)}
    </>
  );
}

/** Every coupled fund: what its next run starts from, whether it can run, and its last one. */
export function CoupledTable({ funds, ticked, open, jobOf, onTick, onOpen, onParentFit }: Props) {
  const ready = funds.filter((f) => f.holds.length === 0).map((f) => f.name);
  return (
    <div className="table-scroll">
      <table className="data-table names-table coupled-table">
        <thead>
          <tr>
            <th className="sel"><input type="checkbox" aria-label="Tick every fund that is ready" disabled={ready.length === 0}
              checked={ready.length > 0 && ready.every((n) => ticked.has(n))} onChange={(e) => onTick(ready, e.target.checked)} /></th>
            <th>Fund</th>
            <th title="The parent fit whose smiles the run uses. Its spot isn't used: both names start from the close">Parent fit</th>
            <th title="The last session both have a stored close for: every run starts there">Close</th>
            <th title="Calls still open at the close, and their notional as a share of the stock holding">Open calls</th>
            <th>Status</th>
            <th>Last run</th>
          </tr>
        </thead>
        <tbody>
          {funds.map((f) => {
            const n = f.calls.filter((c) => c.live).length, last = f.runs[0];
            return (
              <tr key={f.name} className={f.name === open ? "open" : undefined}>
                <td className="sel"><input type="checkbox" aria-label={`Tick ${f.name}`} disabled={f.holds.length > 0}
                  checked={ticked.has(f.name) && f.holds.length === 0} onChange={(e) => onTick([f.name], e.target.checked)} /></td>
                <td className="name"><button type="button" className="link-btn" onClick={() => onOpen(f.name)}>{f.name}</button></td>
                <td>
                  <div className="job-sub">{f.parent_name}</div>
                  {f.parent_fits.length > 0
                    ? <select aria-label={`Parent fit for ${f.name}`} value={f.parent_ts ?? ""} onChange={(e) => onParentFit(f.name, e.target.value)}>
                        {f.parent_fits.map((ts) => <option key={ts} value={ts}>{fmtTs(ts).slice(0, 16)}</option>)}
                      </select>
                    : <span className="muted">no fits yet</span>}
                </td>
                <td>{f.close_date ?? "—"}
                  {f.close_date && <div className="muted job-sub">{fmtNum(f.fund_close)} · {f.parent_name} {fmtNum(f.parent_close)}</div>}</td>
                <td>{f.close_date && f.has_script ? `${n} · ${(100 * sold(f)).toFixed(2)}% sold` : "—"}
                  {f.book_date && <div className="muted job-sub">as of {f.book_date}</div>}</td>
                <td className="coupled-status"><Status fund={f} job={jobOf(f.name)} /></td>
                <td>{last ? fmtTs(last.modified).slice(0, 16) : "—"}
                  {last && <div className="muted job-sub">{last.run.endsWith("_preview") ? "preview, not stored" : "stored"}</div>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
