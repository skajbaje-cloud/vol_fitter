// Rate curves: the SOFR settings LSEG was checked with, and how curves and snaps are written on screen.
import type { CurvePoint, RateCurveIn, RateSnap, SpreadPoint } from "../types";

export const SOFR: RateCurveIn = {
  currency: "USD", label: "SOFR", ric_pattern: "USDSROIS{tenor}Z=R",
  tenors: ["ON", "1W", "1M", "2M", "3M", "6M", "9M", "1Y", "1Y3M", "1Y6M", "1Y9M", "2Y", "2Y3M", "2Y6M", "2Y9M", "3Y", "4Y", "5Y"],
  quote_field: "PRIMACT_1", history_field: "ZERO_YLD1", compounding: "annual", timezone: "America/New_York",
  days: 31, enabled: true, is_default: true,
};

export const parseTenors = (text: string) => text.toUpperCase().split(/[\s,;]+/).filter(Boolean);

/** What's wrong with the settings, in words; empty when they can be saved. */
export function curveProblems(c: RateCurveIn): string[] {
  const out: string[] = [];
  if (!/^[A-Z]{3}$/.test(c.currency)) out.push("Currency is three letters, e.g. USD.");
  if (!c.label.trim()) out.push("Give the curve a name, e.g. SOFR.");
  if (c.ric_pattern.split("{tenor}").length !== 2) out.push("The RIC pattern needs {tenor} once, e.g. USDSROIS{tenor}Z=R.");
  if (c.tenors.length < 2) out.push("List at least two tenors, short to long.");
  if (new Set(c.tenors).size !== c.tenors.length) out.push("A tenor is listed twice.");
  if (!c.quote_field.trim() || !c.history_field.trim()) out.push("Both LSEG fields are needed.");
  return out;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const zoneName = (tz: string) => tz.split("/").pop()!.replace(/_/g, " ");
export const fmtDay = (iso: string) => `${+iso.slice(8, 10)} ${MONTHS[+iso.slice(5, 7) - 1]}`;

/** "28 Dec 10:15" in the curve's own market time. */
export const snapTime = (s: RateSnap) => `${fmtDay(s.market_ts)} ${s.market_ts.slice(11, 16)}`;

export function snapLabel(s: RateSnap): string {
  const what = s.source === "daily" ? `${fmtDay(s.market_ts)} close` : snapTime(s);
  return s.status === "ok" ? what : `${what} · ${s.status}, not used`;
}

/** Change in zero rate since another snap, in bp, by tenor. */
export function changes(now: CurvePoint[], before: CurvePoint[] | undefined): Map<string, number> {
  const was = new Map((before ?? []).map((p) => [p.tenor, p.zero_rate]));
  return new Map(now.filter((p) => was.has(p.tenor)).map((p) => [p.tenor, 1e4 * (p.zero_rate - was.get(p.tenor)!)]));
}

/** A signed change in bp; a move too small to show is plain 0.0. */
export function fmtBp(v: number | undefined): string {
  if (v == null) return "—";
  const s = Math.abs(v).toFixed(1);
  return s === "0.0" ? s : `${v > 0 ? "+" : "−"}${s}`;
}

// Charts by maturity use the square root of time, which spreads out the front, where most expiries are.
export const YEAR_TICKS: [number, string][] = [[1 / 12, "1M"], [0.25, "3M"], [0.5, "6M"], [1, "1Y"], [2, "2Y"], [3, "3Y"], [5, "5Y"], [10, "10Y"], [20, "20Y"], [30, "30Y"]];

/** A marked spread at t years: straight lines between its points, flat beyond them. Points are short to long. */
export function spreadAt(points: SpreadPoint[], t: number): number {
  const j = points.findIndex((p) => p.tenor_years >= t);
  if (j <= 0) return points[j < 0 ? points.length - 1 : 0].spread;
  const a = points[j - 1], b = points[j];
  return a.spread + ((b.spread - a.spread) * (t - a.tenor_years)) / (b.tenor_years - a.tenor_years);
}

const bp = (d: number) => `${d < 0 ? "−" : "+"}${+Math.abs(1e4 * d).toFixed(1)} bp`;
/** "+43 bp", or "+50 bp at 0.5y, +43 bp at 1y". */
export const markText = (m: { points: SpreadPoint[] }) =>
  m.points.length === 1 ? bp(m.points[0].spread) : m.points.map((p) => `${bp(p.spread)} at ${+p.tenor_years.toFixed(2)}y`).join(", ");
