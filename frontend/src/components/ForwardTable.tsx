import { CURVES, CURVE_NAMES, bpsOf, fmtAmount, fmtDate, signed, volGap, type Curve, type PerCurve } from "../lib/carry";
import { CURVE_HELP, HELP } from "../lib/carryHelp";

/** divs: yours that go ex after the expiry before and by this one; cumulative: all of them since the snap. miss: each curve's forward
 *  less the implied one, in dollars. */
export interface ForwardRow {
  expiry: string; T: number; implied: number; error: number; mine: number; miss: PerCurve<number>;
  divs: { date: string; amount: number }[]; cumulative: number;
}
interface Props { rows: ForwardRow[]; spot: number; value: string; why: Record<Curve, string>; onChange: (expiry: string) => void }

export const heading = (c: Curve) => (c === "mark" ? "Contributed" : CURVE_NAMES[c]);
const Tip = ({ help, children, ...th }: { help: string; children: React.ReactNode; className?: string; rowSpan?: number }) => <th {...th} title={help}><span className="tip">{children}</span></th>;

/** Your dividends up to each expiry, the forward they give, and how far each curve is from what call and put prices imply. */
export function ForwardTable({ rows, spot, value, why, onChange }: Props) {
  const pct = (F: number) => `${(100 * F / spot).toFixed(2)}%`;
  const missing = (c: Curve) => rows.every((r) => r.miss[c] == null);
  const miss = (key: string, gap: number | null, error: number) =>
    gap == null ? <td key={key} className="muted">—</td> : <td key={key} className={Math.abs(gap) > error ? "warn-text" : "muted"}>{signed(bpsOf(gap, spot), 1)}</td>;
  return (
    <div className="table-scroll fwd-scroll">
      <table className="stats-table mono-cells fwd-table">
        <thead>
          <tr><Tip rowSpan={2} help={HELP.expiry}>Expiry</Tip><th colSpan={2} className="grp">Your dividends</th><th colSpan={2} className="grp">Forward</th><th colSpan={2} className="grp">Forward, % of spot</th>
            <th colSpan={2 + CURVES.length} className="grp">Miss, bps of spot</th><Tip rowSpan={2} help={HELP.gap}>Calls − puts,<br />vol pts</Tip></tr>
          <tr><Tip help={HELP.since}>Since last</Tip><Tip help={HELP.cumulative}>Cumulative</Tip><Tip help={HELP.implied}>Implied</Tip><Tip help={HELP.mine}>Yours</Tip>
            <Tip help={HELP.impliedPct}>Implied</Tip><Tip help={HELP.minePct}>Yours</Tip><Tip help={HELP.quotes}>Quotes ±</Tip><Tip help={`${HELP.mine}\n\n${HELP.miss}`}>Yours</Tip>
            {CURVES.map((c) => <Tip key={c} className={missing(c) ? "off" : ""} help={`${missing(c) ? `${why[c]}\n\n` : ""}${CURVE_HELP[c]}\n\n${HELP.miss}${c === "forwards" ? ` ${HELP.forwardsMiss}` : ""}`}>{heading(c)}</Tip>)}</tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.expiry} className={r.expiry === value ? "sel-row" : ""}>
              <td><button type="button" className="link-btn" onClick={() => onChange(r.expiry)}>{fmtDate(r.expiry)}</button></td>
              <td title={r.divs.map((d) => `${fmtDate(d.date)}: ${fmtAmount(d.amount)}`).join("\n") || undefined}>{r.divs.length ? r.divs.reduce((s, d) => s + d.amount, 0).toFixed(4) : "—"}</td>
              <td>{r.cumulative ? r.cumulative.toFixed(4) : "—"}</td>
              <td>{r.implied.toFixed(2)}</td><td>{r.mine.toFixed(2)}</td><td>{pct(r.implied)}</td><td>{pct(r.mine)}</td>
              <td className="muted">{bpsOf(r.error, spot).toFixed(1)}</td>{miss("mine", r.mine - r.implied, r.error)}{CURVES.map((c) => miss(c, r.miss[c], r.error))}
              <td>{signed(100 * volGap(r.implied, r.mine, r.T), 2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
