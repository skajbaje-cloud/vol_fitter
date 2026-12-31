import { bpsOf, fmtAmount, fmtDate, signed, volGap } from "../lib/carry";
import type { CarryForward } from "../types";

/** divs: yours that go ex after the expiry before and by this one; cumulative: all of them since the snap. */
export interface ForwardRow {
  expiry: string; T: number; implied: number; error: number; mine: number; guess: CarryForward | undefined;
  divs: { date: string; amount: number }[]; cumulative: number;
}

const SAYS = {
  yours: "The dividends and repo on screen now, with any change you've made",
  "2 Forwards": "The dividends and repo that fit the implied forwards best, held weakly to LSEG's amounts and the discounting spread",
};
const baseSays = (base: string) => (base === "Contributed" ? "The contribution on screen, before any change" : base === "1 LSEG" ? "LSEG's dividends, and repo at the discounting spread"
  : "Nothing contributed or listed by LSEG yet: no dividends, and repo at the discounting spread");

/** Your dividends up to each expiry, and how far each curve's forward is from the one call and put prices imply. A miss inside the quotes' own error is only noise. */
export function ForwardTable({ rows, value, base, rlhfReason, onChange }: { rows: ForwardRow[]; value: string; base: string; rlhfReason: string | null; onChange: (expiry: string) => void }) {
  const miss = (model: number | undefined, implied: number, error: number) =>
    model == null ? <td>—</td> : <td className={Math.abs(model - implied) > error ? "warn-text" : "muted"}>{signed(bpsOf(model - implied, implied), 1)}</td>;
  return (
    <div className="table-scroll fwd-scroll">
      <table className="stats-table mono-cells fwd-table">
        <thead>
          <tr><th rowSpan={2}>Expiry</th><th colSpan={2} className="grp">Your dividends</th><th colSpan={2} className="grp">Forward</th><th colSpan={5} className="grp">Miss, bps of the forward</th><th rowSpan={2}>Calls − puts,<br />vol pts</th></tr>
          <tr><th title="Going ex after the expiry before, up to and on this one">Since last expiry</th><th title="All of them from the snap up to and on this expiry">Cumulative</th>
            <th>Implied</th><th title={SAYS.yours}>Yours</th>
            <th title="How closely the quotes pin the implied forward down. A smaller miss is only noise.">Quotes ±</th><th title={SAYS.yours}>Yours</th><th title={baseSays(base)}>{base}</th><th title={SAYS["2 Forwards"]}>2 Forwards</th>
            <th className={rlhfReason ? "off" : ""} title={rlhfReason ?? undefined}>3 RLHF</th></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.expiry} className={r.expiry === value ? "sel-row" : ""}>
              <td><button type="button" className="link-btn" onClick={() => onChange(r.expiry)}>{fmtDate(r.expiry)}</button></td>
              <td title={r.divs.map((d) => `${fmtDate(d.date)}: ${fmtAmount(d.amount)}`).join("\n") || undefined}>{r.divs.length ? r.divs.reduce((s, d) => s + d.amount, 0).toFixed(4) : "—"}</td>
              <td>{r.cumulative ? r.cumulative.toFixed(4) : "—"}</td>
              <td>{r.implied.toFixed(2)}</td><td>{r.mine.toFixed(2)}</td><td className="muted">{bpsOf(r.error, r.implied).toFixed(1)}</td>
              {miss(r.mine, r.implied, r.error)}{miss(r.guess?.start, r.implied, r.error)}{miss(r.guess?.model, r.guess?.forward ?? r.implied, r.error)}
              <td className={rlhfReason ? "off" : ""}>—</td><td>{signed(100 * volGap(r.implied, r.mine, r.T), 2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
