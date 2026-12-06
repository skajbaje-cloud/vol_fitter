export type XMode = "delta" | "z" | "strike" | "moneyness";
/** How the lower Plots panel compares each series with the baseline. */
export type Compare = "diff" | "ratio";
export type SeriesType = "bidask" | "mid" | "fitted";
export type Route = "plots" | "lab" | "underlyings" | "logs";

export type ExpiryFilter = "all" | "monthly";
/** Where a name's snapshots come from; ibkr_then_lseg re-takes the snapshot from LSEG when IBKR can't deliver. */
export type DataSource = "lseg" | "ibkr" | "ibkr_then_lseg";

/** IBKR underlying and where its options are listed (snapshot/ib_mapping.py). */
export interface IbContract {
  symbol: string;
  secType: "STK" | "IND";
  exchange: string;
  currency: string;
  primaryExchange?: string | null;
  opt_exchange: string;
  trading_classes?: string[] | null;
}

export interface NameOut {
  name_id: number;
  name: string;
  chain_ric: string | null;
  display_name: string | null;
  active: boolean;
  group_name: string | null;
  expiry_filter: ExpiryFilter;
  timezone: string | null;
  last_snapshot_ts: string | null;
  data_source: DataSource | null;              // null = the server default
  ib_contract: IbContract | null;              // as stored; null = the suggestion
  ib_contract_effective: IbContract | null;    // what an IBKR snapshot would use
}

/** Fields sent when registering a new name. */
export interface NameIn {
  name: string;
  chain_ric: string;
  display_name: string | null;
  group_name: string | null;
  expiry_filter: ExpiryFilter;
  active: boolean;
  timezone: string | null;
  data_source?: DataSource | null;
  ib_contract?: IbContract | null;
}

export type NamePatch = Partial<Omit<NameIn, "name">>;

export interface ChainCandidate { chain_ric: string; title: string; preferred: boolean }

/** What LSEG returned for a typed RIC; nothing is in the database yet. */
export interface NameLookup {
  ric: string;
  found: boolean;
  display_name: string | null;
  spot: number | null;
  currency: string | null;
  vol: number | null;
  candidates: ChainCandidate[];
  error: string | null;
  registered: boolean;
  timezone_guess: string | null;
}

/** A chain's contents after full expansion. */
export interface ChainCheck {
  name: string;
  chain_ric: string;
  n_options: number;
  n_expiries: number;
  first_expiry: string | null;
  last_expiry: string | null;
  strike_min: number | null;
  strike_max: number | null;
  underlying_match: number | null;
  duration_sec: number;
}

export interface MaturityParams {
  forward: number | null;
  discount_factor: number | null;
  n_strikes_forward: number | null;
  n_strikes_df: number | null;
  forward_fit_resid: number | null;
  df_fit_resid: number | null;
  sigma_atm: number | null;
  skew: number | null;
  kappa_call: number | null;
  kappa_put: number | null;
  /** sigmoid width the fit was made with; null = before the sigmoid (kinked model) */
  smile_w: number | null;
  smile_fit_rmse: number | null;
  smile_quality_flag: string | null;
  fit_status: string | null;
  pct_inside: number | null;
  n_fit_quotes: number | null;
  n_outliers: number | null;
}

type Nullable = (number | null)[];

export interface SmileOut {
  name: string;
  snapshot_ts: string;
  expiry: string;
  T: number | null;
  spot: number | null;
  /** bid-ask fitter's half-spread floor; "inside" checks use it like the fitter does */
  h_min: number;
  /** today's global sigmoid width (config.SMILE_SIGMOID_W), for drawing an expiry not fitted yet */
  model_w: number;
  params: MaturityParams;
  quotes: {
    strike: number[];
    is_call: boolean[];
    bid: Nullable;
    ask: Nullable;
    bid_iv: Nullable;
    ask_iv: Nullable;
    bid_delta: Nullable;
    ask_delta: Nullable;
    /** forward call-equivalent delta the smile model is evaluated at */
    fwd_delta: Nullable;
  };
}

export interface JobOut {
  id: number;
  kind: "snapshot" | "lookup" | "check" | "fit";
  name: string;
  status: "queued" | "running" | "done" | "failed";
  submitted_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  origin: "manual" | "schedule";
  snapshot_ts: string | null;
  spot: number | null;
  window_vol: number | null;
  window_size: number | null;
  n_quotes: number | null;
  n_maturities: number | null;
  duration_sec: number | null;
  source?: DataSource | null;            // snapshot jobs: where the quotes came from
  quote_delay_sec?: number | null;
  fallback_reason?: string | null;
  n_batches?: number | null;
  n_carry_quotes?: number | null;
  lookup: NameLookup[] | null;
  check: ChainCheck | null;
  fit: FitSnapshotSummary[] | null;
}

/** One line on the Plots chart: which smile, drawn how. */
export interface SeriesSpec {
  id: number;
  name: string;
  snapshot: string;
  expiry: string;
  type: SeriesType;
  baseline: boolean;
}

export type Day = "Mon" | "Tue" | "Wed" | "Thu" | "Fri" | "Sat" | "Sun";
export const DAYS: Day[] = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export interface ScheduleRun {
  name: string;
  scheduled_for_utc: string;
  local_label: string | null;
  status: "queued" | "skipped_busy" | "missed" | "done" | "failed";
  job_id: number | null;
  reason: string | null;
}

/** One name's schedule; times are "HH:MM" local to `timezone`. All *_utc strings are naive UTC. */
export interface ScheduleRow {
  name: string;
  display_name: string | null;
  group_name: string | null;
  active: boolean;
  timezone: string | null;
  enabled: boolean;
  days: Day[];
  times: string[];
  next_fire_utc: string | null;
  next_fire_label: string | null;
  last_run: ScheduleRun | null;
  est_duration_sec: number | null;
}

export interface ScheduleOut { paused: boolean; names: ScheduleRow[] }

export interface ScheduleItemIn { name: string; times: string[]; days: Day[]; enabled: boolean }

export interface SchedulerStatus {
  enabled: boolean;
  paused: boolean;
  last_tick_utc: string | null;
  upcoming: { name: string; fire_utc: string; local_label: string }[];
  recent_runs: ScheduleRun[];
}

export type FitMode = "latest" | "unfitted" | "all" | "snapshot";

/** One snapshot of one name: how many expiries are fitted and how well. */
export interface FitCoverage {
  name: string;
  snapshot_ts: string;
  n_expiries: number;
  n_fitted: number;
  n_ok: number;
  mean_pct_inside: number | null;
  min_pct_inside: number | null;
  n_outliers: number | null;
  last_fit_ts: string | null;
}

export interface ExpiryFit {
  expiry_date: string;
  T: number | null;
  forward: number | null;
  fit_status: string | null;
  smile_quality_flag: string | null;
  pct_inside: number | null;
  smile_fit_rmse: number | null;
  n_fit_quotes: number | null;
  n_outliers: number | null;
  sigma_atm: number | null;
  skew: number | null;
  kappa_put: number | null;
  kappa_call: number | null;
  smile_w: number | null;
  refit: boolean | null;
  anchor_snapshot_ts: string | null;
  fit_ts: string | null;
}

export interface FitSnapshotSummary {
  snapshot_ts: string;
  n_expiries: number;
  n_ok: number;
  mean_pct_inside: number | null;
  min_pct_inside: number | null;
  n_outliers: number;
  n_model_miss: number;
  duration_sec: number;
}

/** Bid-ask spline study (curvature), one expiry. z = Phi^-1(1 - call delta); vols decimal; s2 in vol per z^2. */
export interface WingPeak { z: number | null; s2: number | null; interior: boolean }
export interface SplineExpiry {
  expiry: string;
  T: number;
  forward: number;
  status: "ok" | "too_few" | "failed";
  message: string | null;
  n_bounds: number;
  n_active: number;
  n_broken: number;
  max_break: number;
  roughness: number | null;
  monotone_ok: boolean;
  s2_atm: number | null;
  put_peak: WingPeak;
  call_peak: WingPeak;
  model: { sigma_atm: number; skew: number; kappa_put: number; kappa_call: number; smile_w: number } | null;
  grid_z: number[];
  s: number[];
  s1: number[];
  s2: number[];
  points: {
    strike: number[]; is_call: boolean[];
    z_bid: (number | null)[]; iv_bid: (number | null)[]; z_ask: (number | null)[]; iv_ask: (number | null)[];
    bid_active: boolean[]; ask_active: boolean[]; bid_slack: number[]; ask_slack: number[];
  };
}

/** One expiry of one snapshot over time: forward, discounting and smile params (null until fitted). */
export interface ParamHistoryRow {
  snapshot_ts: string;
  expiry_date: string;
  T: number | null;
  forward: number | null;
  discount_factor: number | null;
  fit_status: string | null;
  smile_quality_flag: string | null;
  pct_inside: number | null;
  sigma_atm: number | null;
  skew: number | null;
  kappa_put: number | null;
  kappa_call: number | null;
  smile_w: number | null;
}

/** Current smile-dynamics mark of one name group ("ALL" = pooled fallback). A pruned coefficient is 0, its se null. */
/** One group's dynamics coefficients, from a trial run (not stored) or saved. A pruned coefficient is 0 with se null. */
export interface DynamicsRow {
  group_name: string;
  lam_a: number; lam_a_se: number | null;
  del_a: number; del_a_se: number | null;
  lam_s: number; lam_s_se: number | null;
  nu_c: number; nu_c_se: number | null;
  nu_p: number; nu_p_se: number | null;
  n_changes: number | null;
  n_names: number | null;
  window_start: string | null;
  window_end: string | null;
  /** sigmoid width of the fits the mark was estimated on */
  smile_w: number | null;
  p_max: number | null;
  n_clusters?: number | null;
}

/** A saved row: the newest per group is its current mark. */
export interface DynamicsMark extends DynamicsRow {
  created_ts: string;
}
