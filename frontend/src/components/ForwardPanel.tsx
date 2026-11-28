import { fmtNum } from "../lib/format";
import type { SmileOut } from "../types";

function pct(v: number | null, digits = 2): string {
  if (v == null || !isFinite(v)) return "—";
  const s = (v * 100).toFixed(digits);
  return `${/^-0\.?0*$/.test(s) ? s.slice(1) : s}%`;      // no "-0.00%"
}

/** The expiry's forward and discount factor (put-call parity fit), with the rate and carry they imply. */
export function ForwardPanel({ smile }: { smile: SmileOut }) {
  const { forward: F, discount_factor: df, n_strikes_forward, n_strikes_df, forward_fit_resid, df_fit_resid } = smile.params;
  const S = smile.spot, T = smile.T;
  const ok = (v: number | null): v is number => v != null && v > 0;
  const rate = ok(df) && ok(T) ? -Math.log(df) / T : null;          // r = −ln(DF) / T
  const carry = ok(F) && ok(S) && ok(T) ? Math.log(F / S) / T : null; // r − q = ln(F/S) / T
  const yieldQ = rate != null && carry != null ? rate - carry : null;
  const rows: [string, string, string?][] = [
    ["Spot", fmtNum(S, 2)],
    ["Forward", fmtNum(F, 2), n_strikes_forward != null ? `${n_strikes_forward} strikes · resid ${fmtNum(forward_fit_resid, 4)}` : undefined],
    ["F / S − 1", ok(F) && ok(S) ? pct(F / S - 1, 3) : "—"],
    ["Discount factor", fmtNum(df, 5), n_strikes_df != null ? `${n_strikes_df} strikes · resid ${fmtNum(df_fit_resid, 5)}` : undefined],
    ["Implied rate r", pct(rate), "−ln(DF) / T"],
    ["Implied carry r − q", pct(carry), "ln(F/S) / T"],
    ["Implied yield q", pct(yieldQ), "dividends + borrow"],
    ["T", fmtNum(T, 4), "years (business days)"],
  ];
  return (
    <div className="panel">
      <div className="panel-head" title="From the put-call parity fit stored with the snapshot. Rates are continuously compounded per year of T.">
        Forward &amp; discounting <span className="muted">ⓘ</span>
      </div>
      <div className="fwd-rows">
        {rows.map(([label, value, hint]) => (
          <div key={label} className="fwd-row">
            <span>{label}</span>
            <b className="mono">{value}</b>
            {hint && <span className="muted fwd-hint">{hint}</span>}
          </div>
        ))}
      </div>
    </div>
  );
}
