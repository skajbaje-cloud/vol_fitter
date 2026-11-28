/** Smile params across snapshots: time windows, per-expiry series, the param-vs-forward regression,
 *  and actual-vs-predicted changes under the smile-dynamics model. */
import type { DynamicsMark, ParamHistoryRow } from "../types";
import { predictParams } from "./dynamics";
import type { ZParams } from "./zquad";

export type HistKey = "sigma_atm" | "skew" | "kappa_put" | "kappa_call";
/** σ atm is shown in vol points; skew and the kurtosis params stay in the model's own units (no rescaling). */
export const HIST_PARAMS: { key: HistKey; label: string; unit: string; scale: number; tick: string; hover: string }[] = [
  { key: "sigma_atm", label: "σ atm", unit: "vol pts", scale: 100, tick: ".2f", hover: ".3f" },
  { key: "skew", label: "skew", unit: "per unit z", scale: 1, tick: ".3~f", hover: ".4f" },
  { key: "kappa_put", label: "κ put", unit: "put-wing σ″ / 2", scale: 1, tick: ".3~f", hover: ".4f" },
  { key: "kappa_call", label: "κ call", unit: "call-wing σ″ / 2", scale: 1, tick: ".3~f", hover: ".4f" },
];
const SCALE = Object.fromEntries(HIST_PARAMS.map((p) => [p.key, p.scale])) as Record<HistKey, number>;

// ---- time window ----

export type WindowPreset = "1D" | "1W" | "1M" | "3M" | "all" | "custom";
export const WINDOW_PRESETS: { value: WindowPreset; label: string }[] = [
  { value: "1D", label: "1D" }, { value: "1W", label: "1W" }, { value: "1M", label: "1M" },
  { value: "3M", label: "3M" }, { value: "all", label: "All" }, { value: "custom", label: "Custom" },
];
const PRESET_DAYS: Partial<Record<WindowPreset, number>> = { "1D": 1, "1W": 7, "1M": 31, "3M": 92 };
export interface TimeWindow { preset: WindowPreset; from: string; to: string }   // from/to: YYYY-MM-DD, custom only

const naive = (ms: number) => new Date(ms).toISOString().slice(0, 19);   // snapshot_ts are naive; keep them that way

/** Server [start, end]; presets count back from the name's latest snapshot, not from now, so stale names still show data. */
export function windowBounds(w: TimeWindow, latest: string | null | undefined): { start?: string; end?: string } {
  if (w.preset === "all") return {};
  if (w.preset === "custom") return { start: w.from ? `${w.from}T00:00:00` : undefined, end: w.to ? `${w.to}T23:59:59` : undefined };
  if (!latest) return {};
  return { start: naive(Date.parse(`${latest.slice(0, 19)}Z`) - PRESET_DAYS[w.preset]! * 86_400_000) };
}

// ---- expiries ----

/** Expiries present, oldest first. */
export const expiriesOf = (rows: ParamHistoryRow[]) => [...new Set(rows.map((r) => r.expiry_date))].sort();

/** About 1M, 3M, 6M and 1Y out from the latest snapshot in the window: a sensible first look. */
export function defaultExpiries(rows: ParamHistoryRow[]): string[] {
  if (!rows.length) return [];
  const last = rows[rows.length - 1].snapshot_ts;
  const live = [...new Set(rows.filter((r) => r.snapshot_ts === last).map((r) => r.expiry_date))].sort();
  const t0 = Date.parse(last.slice(0, 10));
  const pick = [30, 91, 182, 365].map((d) =>
    live.reduce((best, e) => (Math.abs(Date.parse(e) - t0 - d * 864e5) < Math.abs(Date.parse(best) - t0 - d * 864e5) ? e : best), live[0]));
  return [...new Set(pick)];
}

export const isGood = (r: ParamHistoryRow) => r.fit_status === "ok";

/** One expiry's rows in time order. */
export function seriesOf(rows: ParamHistoryRow[], expiry: string) {
  return rows.filter((r) => r.expiry_date === expiry);
}

// ---- param vs forward ----

export type FwdMode = "levels" | "changes";
export interface XY { x: number; y: number; ts: string; ts0?: string }

/**
 * Points for one expiry and param, both in regression units: x = 100·ln F (levels) or 100·Δln F between
 * consecutive used snapshots (changes); y = param or its change, in its display units (HIST_PARAMS). Only `ok` fits unless withFailed.
 */
export function fwdPoints(series: ParamHistoryRow[], key: HistKey, mode: FwdMode, withFailed = false): XY[] {
  const good = series.filter((r) => (withFailed || isGood(r)) && r.forward != null && r.forward > 0 && r[key] != null);
  const k = SCALE[key];
  if (mode === "levels") return good.map((r) => ({ x: 100 * Math.log(r.forward!), y: k * r[key]!, ts: r.snapshot_ts }));
  const out: XY[] = [];
  for (let i = 1; i < good.length; i++) {
    const a = good[i - 1], b = good[i];
    out.push({ x: 100 * Math.log(b.forward! / a.forward!), y: k * (b[key]! - a[key]!), ts: b.snapshot_ts, ts0: a.snapshot_ts });
  }
  return out;
}

// ---- actual vs predicted change (smile dynamics) ----

const T_MIN = 0.02;                                   // as the estimator: expiries closer than this are left out
const ZKEY: Record<HistKey, keyof ZParams> = { sigma_atm: "atm", skew: "skew", kappa_put: "kp", kappa_call: "kc" };
const zParams = (r: ParamHistoryRow): ZParams | null =>
  r.sigma_atm == null || r.skew == null || r.kappa_put == null || r.kappa_call == null ? null
    : { atm: r.sigma_atm, skew: r.skew, kp: r.kappa_put, kc: r.kappa_call };
const median = (v: number[]) => { const s = [...v].sort((a, b) => a - b), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };

/** The name's forward move between consecutive snapshots: the median dlnF across its expiries (as the estimator). */
export function snapshotMoves(rows: ParamHistoryRow[]): Map<string, { t0: string; x: number }> {
  const byTs = new Map<string, Map<string, number>>();
  for (const r of rows) {
    if (r.forward == null || r.forward <= 0 || r.T == null || r.T <= T_MIN) continue;
    if (!byTs.has(r.snapshot_ts)) byTs.set(r.snapshot_ts, new Map());
    byTs.get(r.snapshot_ts)!.set(r.expiry_date, Math.log(r.forward));
  }
  const snaps = [...new Set(rows.map((r) => r.snapshot_ts))].sort();
  const out = new Map<string, { t0: string; x: number }>();
  for (let i = 1; i < snaps.length; i++) {
    const a = byTs.get(snaps[i - 1]), b = byTs.get(snaps[i]);
    if (!a || !b) continue;
    const d = [...b].filter(([e]) => a.has(e)).map(([e, v]) => v - a.get(e)!);
    if (d.length >= 2) out.set(snaps[i], { t0: snaps[i - 1], x: median(d) });
  }
  return out;
}

/** One expiry and param: x = the change the dynamics model predicted, y = the change the fits show (display units). */
export function predPoints(series: ParamHistoryRow[], key: HistKey, moves: Map<string, { t0: string; x: number }>,
  mark: DynamicsMark, withFailed = false): XY[] {
  const byTs = new Map(series.map((r) => [r.snapshot_ts, r]));
  const k = SCALE[key], z = ZKEY[key], out: XY[] = [];
  for (const [t1, { t0, x }] of moves) {
    const a = byTs.get(t0), b = byTs.get(t1);
    if (!a || !b || a.T == null || a.T <= T_MIN || (!withFailed && (!isGood(a) || !isGood(b)))) continue;
    if ((a.smile_w ?? 0) !== (b.smile_w ?? 0)) continue;     // kappas of fits with different widths aren't comparable
    const p0 = zParams(a), p1 = zParams(b);
    if (!p0 || !p1) continue;
    const pred = predictParams(p0, -x / (p0.atm * Math.sqrt(a.T)), mark);
    out.push({ x: k * (pred[z] - p0[z]), y: k * (p1[z] - p0[z]), ts: t1, ts0: t0 });
  }
  return out.sort((p, q) => p.ts.localeCompare(q.ts));
}

export interface PredFit { n: number; slope: number | null; rho: number | null; skill: number | null }

/** slope of actual on predicted through the origin (1 = calibrated), correlation, and skill = 1 - MAE / MAE(no change). */
export function predFit(pts: XY[]): PredFit {
  const n = pts.length;
  if (n < 3) return { n, slope: null, rho: null, skill: null };
  const sxx = pts.reduce((t, p) => t + p.x * p.x, 0), sxy = pts.reduce((t, p) => t + p.x * p.y, 0);
  const absY = pts.reduce((t, p) => t + Math.abs(p.y), 0), absE = pts.reduce((t, p) => t + Math.abs(p.y - p.x), 0);
  return { n, slope: sxx > 0 ? sxy / sxx : null, rho: ols(pts).rho, skill: absY > 0 ? 1 - absE / absY : null };
}

export interface Fit { n: number; beta: number | null; alpha: number | null; rho: number | null; se: number | null }

/** OLS y = α + β·x with Pearson ρ and β's standard error. β is the param's display units per +1% forward (x is 100·ln F). */
export function ols(pts: XY[]): Fit {
  const n = pts.length;
  if (n < 3) return { n, beta: null, alpha: null, rho: null, se: null };
  const mx = pts.reduce((t, p) => t + p.x, 0) / n, my = pts.reduce((t, p) => t + p.y, 0) / n;
  let sxx = 0, syy = 0, sxy = 0;
  for (const p of pts) { sxx += (p.x - mx) ** 2; syy += (p.y - my) ** 2; sxy += (p.x - mx) * (p.y - my); }
  if (sxx <= 0) return { n, beta: null, alpha: null, rho: null, se: null };
  const beta = sxy / sxx, alpha = my - beta * mx;
  const rho = syy > 0 ? sxy / Math.sqrt(sxx * syy) : null;
  const sse = Math.max(syy - beta * sxy, 0);
  return { n, beta, alpha, rho, se: Math.sqrt(sse / (n - 2) / sxx) };
}
