import { useState } from "react";
import { ADDED, CURVES, bpText, crossesExpiry, fmtAmount, fmtDate, weekday, type Curve, type DivRow, type PerCurve } from "../lib/carry";
import { CURVE_HELP, HELP } from "../lib/carryHelp";
import { DateInput } from "./DateInput";
import { heading } from "./ForwardTable";
import { NumInput } from "./NumInput";
import { TickSlider } from "./TickSlider";

const REACH = 25;                 // trading days a date slider goes either way
const YEAR = 252;                 // and how far ahead dividends show for a name with no snap
const LOCK = <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true"><path d="M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4" /></svg>;
const OPEN = <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true"><path d="M5 11h14v10H5zM8 11V7a4 4 0 0 1 7.5-2" /></svg>;

interface Props {
  rows: DivRow[]; tradingDays: string[]; expiries: string[];
  repo: number; repos: PerCurve<number>; repoError: number | null;       // yours, each curve's, and how well the forwards pin theirs down
  start: number;                  // the discounting spread
  why: Record<Curve, string>;     // for a curve that isn't there
  onRow: (key: string, patch: Partial<DivRow>) => void; onRemove: (key: string) => void; onAdd: () => void; onRepo: (repo: number) => void;
}

/** Each dividend under the curves, with yours on sliders; repo is the last row. Dividends no option sees yet are folded away. */
export function DividendTable({ rows, tradingDays, expiries, repo, repos, repoError, start, why, onRow, onRemove, onAdd, onRepo }: Props) {
  const last = tradingDays.length - 1;
  const indexOf = (day: string) => { const i = tradingDays.findIndex((d) => d >= day); return i < 0 ? last : i; };
  const ends = expiries.map((e) => ({ e, at: (tradingDays[indexOf(e)] === e ? indexOf(e) : indexOf(e) - 1) + 0.5 }));     // a dividend past this mark goes ex after e
  const [all, setAll] = useState(false);
  const end = expiries[expiries.length - 1] ?? tradingDays[Math.min(YEAR, last)], later = rows.filter((r) => r.date > end && r.kind !== "manual");
  const shown = all ? rows : rows.filter((r) => !later.includes(r) || (r.from && (r.from.amount !== r.amount || r.from.date !== r.date)));
  const says = (r: DivRow): PerCurve<number> => ({ mark: r.mark?.amount ?? null, lseg: r.lseg, forwards: r.forwards, rlhf: r.rlhf });
  const off = (c: Curve) => (repos[c] == null ? "off" : undefined);

  return (
    <div className="table-scroll">
      <table className="data-table div-table">
        <thead><tr><th title={HELP.exDate}><span className="tip">Ex-date</span></th>
          {CURVES.map((c) => <th key={c} className={off(c)} title={`${repos[c] == null ? `${why[c]}\n\n` : ""}${CURVE_HELP[c]}`}><span className="tip">{heading(c)}</span>{c === "rlhf" && repos[c] == null && <small><br />not ready</small>}</th>)}
          <th title={HELP.amount}><span className="tip">Your amount</span></th><th title={HELP.date}><span className="tip">Your date</span></th><th aria-label="Lock" /></tr></thead>
        <tbody>
          {shown.map((r) => {
            const base = Math.max(r.lseg ?? 0, r.mark?.amount ?? 0, r.forwards ?? 0, r.lsegDate ? 0 : r.amount, 0.005), max = Math.max(2 * base, r.amount);
            const home = indexOf(r.lsegDate ?? r.date), i = indexOf(r.date), lo = Math.max(0, Math.min(home - REACH, i)), hi = Math.min(last, Math.max(home + REACH, i));
            const what = r.lsegDate ? `dividend of ${fmtDate(r.lsegDate)}` : "added dividend", moved = r.lsegDate != null && r.date !== r.lsegDate;
            return (
              <tr key={r.key} className={r.locked ? "locked" : ""}>
                <td title={r.basis}>{r.lsegDate ? <>{fmtDate(r.lsegDate)}<div className="sub">{r.kind === "announced" ? "announced" : r.basis.replace(/^date /, "").replace(/, (latest amount|amount paid).*/, "")}</div></>
                  : r.basis === ADDED || !r.mark ? <span className="muted">{ADDED}</span> : <>{fmtDate(r.mark.lseg_ex_date ?? r.mark.ex_date)}<div className="sub">{r.basis}</div></>}</td>
                {CURVES.map((c) => <td key={c} className={off(c)}>{fmtAmount(says(r)[c])}</td>)}
                <td><div className="slide">
                  <NumInput label={`Amount, ${what}`} value={r.amount} digits={4} min={0} disabled={r.locked} onChange={(amount) => onRow(r.key, { amount })} />
                  <TickSlider label={`Amount, ${what}`} value={r.amount} min={0} max={max} step={max < 5 ? 0.001 : 0.01} disabled={r.locked}
                    ticks={[...(r.lseg != null ? [{ at: r.lseg, label: "LSEG" }] : []), ...(r.forwards != null ? [{ at: r.forwards, label: "Forwards", strong: true }] : [])]}
                    onChange={(amount) => onRow(r.key, { amount })} />
                </div></td>
                <td><div className="slide">
                  {r.kind === "manual" ? <DateInput label={`Date, ${what}`} value={r.date} days={tradingDays} onChange={(date) => onRow(r.key, { date })} />
                    : <span className={`date${moved ? " moved" : ""}`}>{weekday(r.date)} {fmtDate(r.date)}</span>}
                  <TickSlider label={`Date, ${what}`} text={fmtDate(r.date)} value={i} min={lo} max={hi} step={1} disabled={r.locked}
                    ticks={ends.map(({ e, at }) => ({ at, label: `expiry ${fmtDate(e)}`, strong: true }))} onChange={(j) => onRow(r.key, { date: tradingDays[j] })} />
                </div>
                  {moved && !crossesExpiry(r.lsegDate!, r.date, expiries) && <div className="sub">No expiry in between, so vols barely move</div>}</td>
                <td>{r.kind === "manual" ? <button type="button" className="icon-btn" aria-label="Remove this dividend" title="Remove" onClick={() => onRemove(r.key)}>×</button>
                  : <button type="button" className="icon-btn lock" aria-pressed={r.locked} aria-label={`${r.locked ? "Unlock" : "Lock"} the ${what}`} title={r.locked ? "Locked" : "Lock"}
                    onClick={() => onRow(r.key, { locked: !r.locked })}>{r.locked ? LOCK : OPEN}</button>}</td>
              </tr>
            );
          })}
          <tr className="repo-row">
            <td>Repo<div className="sub">over the curve</div></td>
            {CURVES.map((c) => <td key={c} className={off(c)}>{repos[c] == null ? "—" : bpText(repos[c]!)}{c === "forwards" && repoError != null && <span className="muted"> ± {(1e4 * repoError).toFixed(0)}</span>}</td>)}
            <td colSpan={2}><div className="slide">
              <NumInput label="Repo in bp" value={1e4 * repo} digits={0} min={-10000} max={10000} onChange={(v) => onRepo(v / 1e4)} /><span className="muted">bp</span>
              <TickSlider label="Repo in bp" value={Math.round(1e4 * repo)} min={Math.min(-200, Math.floor(1e4 * repo))} max={Math.max(200, Math.ceil(1e4 * repo))} step={1}
                ticks={[{ at: 0, label: "0: general collateral" }, { at: 1e4 * start, label: "Discounting spread", strong: true }]} onChange={(v) => onRepo(v / 1e4)} />
            </div><div className="sub">Marks: 0, where stock borrows at the curve, and the discounting spread it starts from. Specials sit below 0.</div></td><td />
          </tr>
        </tbody>
      </table>
      <div className="div-foot"><button type="button" className="btn-secondary btn-xs" onClick={onAdd}>Add a dividend</button>
        {later.length > 0 && <button type="button" className="link-btn" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? "Hide" : "Show"} the {later.length} after {expiries.length ? `the last expiry, ${fmtDate(end)}` : fmtDate(end)}</button>}</div>
    </div>
  );
}
