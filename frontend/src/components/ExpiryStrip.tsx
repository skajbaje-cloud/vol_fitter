import { signed } from "../lib/carry";
import { fmtDay } from "../lib/rates";

export interface StripItem { expiry: string; gap: number; miss: number; error: number; nDivs: number }     // gap: decimal vol, calls minus puts; miss, error: bps of spot

const FULL = 0.01;               // a vol point apart is as strong as the colour gets
function shade(i: StripItem): string | undefined {
  if (Math.abs(i.miss) <= i.error) return undefined;                                                    // within what the quotes can tell
  return `rgba(${i.gap > 0 ? "57, 135, 229" : "217, 89, 38"}, ${(0.16 + 0.5 * Math.min(Math.abs(i.gap) / FULL, 1)).toFixed(2)})`;
}

/** One box per expiry: how far call vols sit above (blue) or below (orange) put vols under your curve. */
export function ExpiryStrip({ items, value, onChange }: { items: StripItem[]; value: string; onChange: (expiry: string) => void }) {
  return (
    <div className="exp-strip" role="group" aria-label="Expiry">
      {items.map((i, j) => (
        <button key={i.expiry} type="button" className={`exp-box${i.expiry === value ? " active" : ""}`} aria-pressed={i.expiry === value}
          style={{ background: shade(i) }} onClick={() => onChange(i.expiry)}
          title={`At the money, call vols are ${Math.abs(100 * i.gap).toFixed(2)} vol points ${i.gap < 0 ? "below" : "above"} put vols under your curve.\nYour forward is ${signed(-i.miss, 1)} bps of spot from the implied one, which is good to ±${i.error.toFixed(1)}.${i.nDivs ? ` ${i.nDivs} dividend${i.nDivs > 1 ? "s" : ""} since the expiry before.` : ""}`}>
          <span>{fmtDay(i.expiry)}{(j === 0 || items[j - 1].expiry.slice(0, 4) !== i.expiry.slice(0, 4)) && <small> {i.expiry.slice(2, 4)}</small>}</span>
          <b className="mono">{signed(100 * i.gap, 2)}</b>
          <i className="exp-divs" aria-hidden="true">{"•".repeat(Math.min(i.nDivs, 4))}</i>
        </button>
      ))}
    </div>
  );
}
