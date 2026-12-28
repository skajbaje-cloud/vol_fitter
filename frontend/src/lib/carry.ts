// Dividends tab: the three curves side by side, the one being edited, and what a forward's miss does to call and put vols.
import type { CarryDiv, CarryGuess, CarryMark, CarryMarket, CarrySchedule, DivKind, MarkedDiv, StartedFrom } from "../types";
import { fmtDay } from "./rates";

export type Curve = Exclude<StartedFrom, "mark">;
export const CURVE_NAMES: Record<StartedFrom, string> = { lseg: "1 LSEG", forwards: "2 Forwards", rlhf: "3 RLHF", mark: "Last contributed" };

/** One dividend: what the curves say and what the user has set. Curves never move a date, so they share the row. */
export interface DivRow {
  key: string; kind: DivKind; basis: string;
  lsegDate: string | null; lseg: number | null; forwards: number | null; rlhf: number | null;
  date: string; amount: number; locked: boolean;
  from: { date: string; amount: number } | null;                          // where it started; null: added by the user
}

export function rowsFrom(curve: Curve, schedule: CarrySchedule, guess: CarryGuess | null, rlhf: CarryDiv[]): DivRow[] {
  return schedule.dividends.map((d, i) => {
    const row = { key: `d${i}`, kind: d.kind, basis: d.basis, lsegDate: d.ex_date, lseg: d.amount, forwards: guess?.dividends[i]?.amount ?? null,
      rlhf: rlhf[i]?.amount ?? null, date: d.ex_date, locked: d.fixed };
    return begin({ ...row, amount: row[curve] ?? d.amount, from: null });
  });
}
const begin = (r: DivRow): DivRow => ({ ...r, from: { date: r.date, amount: r.amount } });

const days = (a: string, b: string) => Math.abs(Date.parse(a) - Date.parse(b)) / 864e5;
const SAME_DIVIDEND = 21;         // days: LSEG's date for a dividend can shift a little between fetches

/** A contribution laid over today's schedule. Each dividend keeps the contributed amount, and its date if that was moved.
 *  LSEG wins where it has since announced one, and for dividends beyond what was contributed; paid ones drop out. */
export function rowsFromMark(mark: CarryMark, schedule: CarrySchedule, guess: CarryGuess | null, rlhf: CarryDiv[]): DivRow[] {
  const left = mark.dividends.filter((d) => d.ex_date > schedule.market.trade_date);
  const rows = rowsFrom("lseg", schedule, guess, rlhf).map((r) => {
    const near = left.filter((d) => d.lseg_ex_date && days(d.lseg_ex_date, r.lsegDate!) <= SAME_DIVIDEND)
      .sort((a, b) => days(a.lseg_ex_date!, r.lsegDate!) - days(b.lseg_ex_date!, r.lsegDate!))[0];
    if (!near) return r;
    left.splice(left.indexOf(near), 1);
    const moved = near.ex_date !== near.lseg_ex_date;
    if (r.kind === "announced" && !(near.kind === "announced" && (moved || near.amount !== near.lseg_amount))) return r;
    return begin({ ...r, amount: near.amount, date: moved ? near.ex_date : r.date });
  });
  return [...rows, ...left.map((d, i): DivRow => ({ key: `c${i}`, kind: "manual", basis: d.kind === "manual" ? "added by you" : "no longer in LSEG's schedule",
    lsegDate: null, lseg: null, forwards: null, rlhf: null, date: d.ex_date, amount: d.amount, locked: false, from: null }))].sort((a, b) => a.date.localeCompare(b.date));
}

/** Rows as they are saved. A dividend struck out (amount 0) is kept as such, so it doesn't come back from LSEG's schedule. */
export const toMarked = (rows: DivRow[]): MarkedDiv[] => rows.filter((r) => r.lsegDate || r.amount > 0).map((r) => ({
  ex_date: r.date, amount: r.amount, kind: r.kind, lseg_ex_date: r.lsegDate, lseg_amount: r.lseg,
  edited: !r.from || r.from.date !== r.date || r.from.amount !== r.amount }));
export const paid = (rows: { date: string; amount: number }[]) => rows.filter((r) => r.amount > 0).map((r) => ({ ex_date: r.date, amount: r.amount }));

export const repoFrom = (curve: Curve, m: CarryMarket, guess: CarryGuess | null, rlhf: number | null) =>
  (curve === "forwards" ? guess?.repo : curve === "rlhf" ? rlhf : null) ?? m.discount_spread;

/** An amount to the nearest hundredth of a cent, which is as fine as anyone pays. */
export const cents = (x: number) => Math.round(x * 1e4) / 1e4;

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
  return `${curve} · discounting ${bpText(m.discount_spread)} · ${m.american ? "American" : "European"} options${m.style_known ? "" : " (assumed from the RIC)"}`;
}
