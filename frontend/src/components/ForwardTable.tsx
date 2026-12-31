import { fmtDate, signed, volGap } from "../lib/carry";
import type { CarryForward } from "../types";

export interface ForwardRow { expiry: string; T: number; implied: number; error: number; mine: number; guess: CarryForward | undefined }

/** How far each curve's forward is from the one call and put prices imply. A miss inside the error is only noise. */
export function ForwardTable({ rows, value, base, rlhfReason, onChange }: { rows: ForwardRow[]; value: string; base: string; rlhfReason: string | null; onChange: (expiry: string) => void }) {
  const miss = (model: number | undefined, implied: number, error: number) =>
    model == null ? <td>—</td> : <td className={Math.abs(model - implied) > error ? "warn-text" : "muted"}>{signed(model - implied, 2)}</td>;
  return (
    <div className="table-scroll fwd-scroll">
      <table className="stats-table mono-cells">
        <thead><tr><th>Expiry</th><th>Implied forward</th><th>Yours</th><th>Yours, miss</th><th>{base}, miss</th><th>2 Forwards, miss</th>
          <th className={rlhfReason ? "off" : ""} title={rlhfReason ?? undefined}>3 RLHF, miss</th><th>Calls − puts, vol pts</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.expiry} className={r.expiry === value ? "sel-row" : ""}>
              <td><button type="button" className="link-btn" onClick={() => onChange(r.expiry)}>{fmtDate(r.expiry)}</button></td>
              <td>{r.implied.toFixed(2)} <span className="muted">± {r.error.toFixed(2)}</span></td><td>{r.mine.toFixed(2)}</td>
              {miss(r.mine, r.implied, r.error)}{miss(r.guess?.start, r.guess?.forward ?? r.implied, r.error)}{miss(r.guess?.model, r.guess?.forward ?? r.implied, r.error)}
              <td className={rlhfReason ? "off" : ""}>—</td><td>{signed(100 * volGap(r.implied, r.mine, r.T), 2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
