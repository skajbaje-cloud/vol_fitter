// Dividends tab: the curves side by side, the one being edited, and what a forward's miss does to call and put vols.
import type { CarryDiv, CarryGuess, CarryMark, CarryMarket, CarrySchedule, DivKind, MarkedDiv, StartedFrom } from "../types";
import { fmtDay } from "./rates";

export type Curve = Exclude<StartedFrom, "manual">;
export const CURVES: Curve[] = ["mark", "lseg", "forwards", "rlhf"];
/** One value per curve; null: that curve isn't there. */
export type PerCurve<T> = Record<Curve, T | null>;
export const CURVE_NAMES: Record<StartedFrom, string> = { mark: "Last contributed", lseg: "1 LSEG", forwards: "2 Forwards", rlhf: "3 RLHF", manual: "nothing" };

/** One dividend: what each curve says and what the user has set. Curves 2 and 3 never move a date. */
export interface DivRow {
  key: string; kind: DivKind; basis: string;
  lsegDate: string | null; lseg: number | null;                           // null: not on LSEG's list
  mark: MarkedDiv | null;                                                 // as contributed
  forwards: number | null; rlhf: number | null;
  date: string; amount: number; locked: boolean;
  from: { date: string; amount: number } | null;                          // where it started; null: added by the user
}

const days = (a: string, b: string) => Math.abs(Date.parse(a) - Date.parse(b)) / 864e5;
export const ADDED = "added by you";
const SAME_DIVIDEND = 21;         // days: LSEG's date for a dividend can shift a little between fetches

/** LSEG's dividends with a contribution's beside them, and the ones only the contribution has. Paid ones drop out. */
export function dividendRows(schedule: CarrySchedule, mark: CarryMark | null, rlhf: CarryDiv[]): DivRow[] {
  const left = (mark?.dividends ?? []).filter((d) => d.ex_date > schedule.start), found = new Map<string, MarkedDiv>();
  // First by the LSEG date each was contributed under, then dividends typed in before LSEG listed them.
  for (const dateOf of [(d: MarkedDiv) => d.lseg_ex_date, (d: MarkedDiv) => (d.lseg_ex_date ? null : d.ex_date)])
    for (const { ex_date } of schedule.dividends) {
      if (found.has(ex_date)) continue;
      const near = left.filter((d) => dateOf(d) && days(dateOf(d)!, ex_date) <= SAME_DIVIDEND).sort((a, b) => days(dateOf(a)!, ex_date) - days(dateOf(b)!, ex_date))[0];
      if (near) { found.set(ex_date, near); left.splice(left.indexOf(near), 1); }
    }
  const listed = schedule.dividends.map((d, i): DivRow => ({ key: `d${i}`, kind: d.kind, basis: d.basis, lsegDate: d.ex_date, lseg: d.amount, mark: found.get(d.ex_date) ?? null,
    forwards: null, rlhf: rlhf[i]?.amount ?? null, date: d.ex_date, amount: d.amount, locked: d.fixed, from: null }));
  const own = left.map((d, i): DivRow => ({ key: `c${i}`, kind: "manual", basis: d.kind === "manual" ? ADDED : schedule.fetched_ts ? "not on LSEG's list now" : "LSEG's when contributed", lsegDate: null, lseg: null, mark: d,
    forwards: null, rlhf: null, date: d.ex_date, amount: d.amount, locked: false, from: null }));
  return byDate([...listed, ...own]);
}
const byDate = (rows: DivRow[]) => rows.sort((a, b) => a.date.localeCompare(b.date));

const movedOn = (d: MarkedDiv) => d.ex_date !== d.lseg_ex_date;
/** LSEG has announced this dividend since it was contributed, and it isn't one the user set against an announcement. */
export const announcedSince = (r: DivRow) => r.kind === "announced" && !!r.mark && !(r.mark.kind === "announced" && (movedOn(r.mark) || r.mark.amount !== r.mark.lseg_amount))
  && (r.mark.amount !== r.lseg || r.mark.ex_date !== r.lsegDate);

/** The rows as one curve has them. Last contributed keeps the contributed amounts, and dates that were moved; LSEG fills in what it has
 *  announced since and dividends beyond the contribution. */
export function startAt(curve: Curve, rows: DivRow[]): DivRow[] {
  return byDate(rows.filter((r) => curve !== "lseg" || r.lsegDate).map((r) => {
    const m = curve === "lseg" || announcedSince(r) ? null : r.mark;
    const date = m && (movedOn(m) || !r.lsegDate) ? m.ex_date : r.lsegDate ?? r.date;
    const amount = (curve === "forwards" ? r.forwards : curve === "rlhf" ? r.rlhf : null) ?? m?.amount ?? r.lseg ?? r.amount;
    return { ...r, date, amount, from: r.lsegDate || r.mark ? { date, amount } : null };
  }));
}

/** What a fit to the forwards moves, and its answer put back on the same rows. Amounts are what each is held weakly to: LSEG's, or yours where
 *  you set one. Held to a contributed fit instead, every refit would move further from both. */
export const fitStart = (rows: DivRow[]) => rows.filter((r) => r.amount > 0).map((r) => ({ key: r.key, ex_date: r.date, kind: r.kind, fixed: r.locked,
  amount: r.mark?.edited && r.amount === r.mark.amount ? r.amount : r.lseg || r.mark?.lseg_amount || r.amount }));
export function withFit(rows: DivRow[], start: DivRow[], guess: CarryGuess): DivRow[] {
  const got = new Map(fitStart(start).map((r, i) => [r.key, guess.dividends[i]?.amount ?? null]));
  return rows.map((r) => ({ ...r, forwards: got.get(r.key) ?? null }));
}

const moved = (r: DivRow) => !r.from || r.from.date !== r.date || r.from.amount !== r.amount;
const asContributed = (r: DivRow) => !!r.mark && r.mark.amount === r.amount && r.mark.ex_date === r.date;
/** Rows as they are saved. A dividend struck out (amount 0) is kept as such, so it doesn't come back from LSEG's schedule.
 *  One that LSEG's list doesn't have now keeps what LSEG said when it was contributed, which refits are held to.
 *  edited: set by the user, now or in the contribution it came from, rather than taken from a curve. */
export const toMarked = (rows: DivRow[]): MarkedDiv[] => rows.filter((r) => r.lsegDate || r.amount > 0).map((r) => ({
  ex_date: r.date, amount: r.amount, kind: r.lsegDate ? r.kind : r.mark?.kind ?? r.kind, lseg_ex_date: r.lsegDate ?? r.mark?.lseg_ex_date ?? null, lseg_amount: r.lseg ?? r.mark?.lseg_amount ?? null,
  edited: moved(r) || (asContributed(r) && r.mark!.edited) }));
export const paid = (rows: { date: string; amount: number }[]) => rows.filter((r) => r.amount > 0).map((r) => ({ ex_date: r.date, amount: r.amount }));

/** Where a dividend typed in next to these most likely goes: one more step along, or a month out for the first. */
export function nextDate(rows: DivRow[], tradingDays: string[]): string {
  const [last, before] = rows.map((r) => r.date).sort().reverse(), step = !last ? 30 : before && days(last, before) > SAME_DIVIDEND ? days(last, before) : 91;
  const want = new Date(Date.parse(last ?? tradingDays[0]) + step * 864e5).toISOString().slice(0, 10);
  return tradingDays.find((d) => d >= want) ?? tradingDays[tradingDays.length - 1];
}

/** An amount to the nearest hundredth of a cent, which is as fine as anyone pays. */
export const cents = (x: number) => Math.round(x * 1e4) / 1e4;

/** A gap in a forward's price, in bps of the stock price. */
export const bpsOf = (gap: number, spot: number) => 1e4 * gap / spot;

/** Call vol minus put vol at the money when the model forward is off: (implied - model) / (0.4 F sqrt(T)). Positive: calls
 *  sit above puts, so the forward is too low there and dividends before it are too big. */
export const volGap = (implied: number, model: number, T: number) => (implied - model) / (0.398942 * model * Math.sqrt(T));

/** The expiries on either side of a move, so the screen can say when a new date changes nothing. */
export function crossesExpiry(from: string, to: string, expiries: string[]): boolean {
  const [a, b] = from < to ? [from, to] : [to, from];
  return expiries.some((e) => a <= e && e < b);
}

/** The first expiry after the first dividend that isn't locked: where dragging shows most. */
export function startExpiry(expiries: string[], rows: DivRow[]): string {
  const first = rows.find((r) => !r.locked)?.date;
  return (first && expiries.find((e) => e >= first)) || expiries[Math.floor(expiries.length / 2)] || "";
}

export const signed = (x: number, digits: number) => {
  const s = Math.abs(x).toFixed(digits);
  return Number(s) === 0 ? s : `${x < 0 ? "−" : "+"}${s}`;
};
export const bpText = (x: number) => `${signed(1e4 * x, 0)} bp`;
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
export const fmtDate = (iso: string) => `${fmtDay(iso)} ${iso.slice(0, 4)}`;
export const weekday = (iso: string) => WEEKDAYS[new Date(`${iso}T00:00:00Z`).getUTCDay()];
export const fmtAmount = (x: number | null) => (x == null ? "—" : x.toFixed(x >= 10 ? 3 : 4));

export function marketText(m: CarryMarket): string {
  const curve = `${m.curve_name} ${fmtDay(m.curve_market_ts)} ${m.curve_source === "daily" ? "close" : m.curve_market_ts.slice(11, 16)}`;
  return `${curve} · discounting ${bpText(m.discount_spread)}${m.spread_later ? " (first marked after this snap)" : ""} · ${m.american ? "American" : "European"} options${m.style_known ? "" : " (assumed from the RIC)"}`;
}
