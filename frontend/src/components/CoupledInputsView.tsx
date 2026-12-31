import type { CoupledName } from "../types";

const pct = (v: number, d = 2) => `${(100 * v).toFixed(d)}%`;

/** What one fund's run starts from: the calls its script lists, and the parent's monthlies with how well each was fitted. */
export function CoupledInputsView({ f }: { f: CoupledName }) {
  return (
    <div className="plots-layout coupled-inputs">
      <div className="panel">
        <div className="panel-head">Calls in the script{f.book_date ? `, as of ${f.book_date}` : ""}</div>
        {f.calls.length === 0 ? <div className="muted empty">None listed.</div> : (
          <table className="stats-table">
            <thead><tr><th>maturity</th><th>weight</th><th>strike</th><th title={`Strike over ${f.parent_name}'s close`}>% of close</th><th /></tr></thead>
            <tbody>
              {f.calls.map((c) => (
                <tr key={`${c.expiry}-${c.strike}-${c.weight}`} className={c.live === false ? "off" : undefined}>
                  <td className="mono">{c.expiry}</td>
                  <td className="mono">{pct(c.weight)}</td>
                  <td className="mono">{c.strike.toFixed(2)}</td>
                  <td className="mono">{f.parent_close ? pct(c.strike / f.parent_close, 1) : "—"}</td>
                  <td className="muted">{c.live === false ? "expired, skipped" : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {f.next_sale && <div className="note coupled-foot">First simulated sale: <span className="mono">{f.next_sale}</span></div>}
      </div>
      <div className="panel">
        <div className="panel-head">{f.parent_name}&apos;s monthlies in this fit</div>
        {f.months.length === 0 ? <div className="muted empty">No fit to show.</div> : (
          <table className="stats-table">
            <thead>
              <tr>
                <th>expiry</th>
                <th title="Average (RMS) distance of the smile from its quotes' mid vols, between 5 and 95 delta. Over 1 vol point holds the run">miss, vol pts</th>
                <th title="Share of quotes the smile runs inside the bid-ask of. Tight quotes make this low on a good fit">inside</th>
                <th title="The fitter's own verdict. A failed expiry with a small miss is used">fit</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {f.months.map((m) => (
                <tr key={m.expiry} className={m.used || m.problem || f.holds.length > 0 ? undefined : "off"}>
                  <td className="mono">{m.expiry}</td>
                  <td className="mono">{m.miss == null ? "—" : (100 * m.miss).toFixed(2)}</td>
                  <td className="mono">{m.inside == null ? "—" : pct(m.inside, 0)}</td>
                  <td>{m.status ?? "—"}</td>
                  <td className={m.problem ? "warn-text" : "muted"}>{m.problem ?? (m.used ? "used" : "")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
