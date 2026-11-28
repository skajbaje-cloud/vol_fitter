/** Smile params across snapshots: time windows, per-expiry series and the param-vs-forward regression. */
import type { ParamHistoryRow } from "../types";

export type HistKey = "sigma_atm" | "skew" | "kappa_put" | "kappa_call";
/** σ atm is shown in vol points; skew and the kurtosis params stay in the model's own units (no rescaling). */
export const HIST_PARAMS: { key: HistKey; label: string; unit: string; scale: number; tick: string; hover: string }[] = [
  { key: "sigma_atm", label: "σ atm", unit: "vol pts", scale: 100, tick: ".2f", hover: ".3f" },
  { key: "skew", label: "skew", unit: "per unit z", scale: 1, tick: ".3~f", hover: ".4f" },
  { key: "kappa_put", label: "κ put", unit: "extra vol at z = +1", scale: 1, tick: ".3~f", hover: ".4f" },
  { key: "kappa_call", label: "κ call", unit: "extra vol at z = −1", scale: 1, tick: ".3~f", hover: ".4f" },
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
