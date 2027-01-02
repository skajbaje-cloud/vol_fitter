export type XMode = "delta" | "z" | "strike" | "moneyness";
/** How the lower Plots panel compares each series with the baseline. */
export type Compare = "diff" | "ratio";
export type SeriesType = "bidask" | "mid" | "fitted";
export type Route = "plots" | "lab" | "coupling" | "gpiq" | "coupled" | "divrepo" | "rates" | "dividends" | "underlyings" | "logs";
/** The forward quotes are put on: implied (put-call parity, as snapped) or built from the name's div repo. */
export type ForwardSource = "implied" | "div_repo";
/** What a fit was made on, or a view is shown on: a forward above with European vols, or American pricing. */
export type PricedOn = ForwardSource | "american" | "marked";

export interface ReportOut { run: string; modified: string; size_kb: number }

export interface SmileCurve { k: number[]; z: number[]; vol: number[] }   // ln(K/F); Phi^-1(call delta)
export interface GpiqExpiry {
  expiry: string; T: number; w: number;
  gpiq_params: number[]; ndx_params: number[];      // (sigma_atm, skew, kappa_put, kappa_call)
  gpiq_fit_rmse_pts: number | null; forward_check: number | null; gpiq_forward_ratio: number | null;
  points: SmileCurve; gpiq_curve: SmileCurve; ndx_curve: SmileCurve; ndx_model: SmileCurve | null;
}
export interface GpiqSurface { run: string; spot: number; nav0: number; assumptions: string[]; expiries: GpiqExpiry[] }

export type ExpiryFilter = "all" | "monthly";

export interface NameOut {
  name_id: number;
  name: string;
  chain_ric: string | null;
  display_name: string | null;
  active: boolean;
  group_name: string | null;
  expiry_filter: ExpiryFilter;
  timezone: string | null;
  parent_name: string | null;     // coupled: surface modelled from this name's fit by its strategy script
  currency: string | null;        // picks the discount curve of a div repo forward
  forward_source: ForwardSource;  // the forward its fits use
  exercise_style: "A" | "E" | null;   // American or European options, from LSEG; null: not asked yet
  force_european: boolean;        // false: fits price American options as American
  last_snapshot_ts: string | null;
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
  parent_name?: string | null;
  currency?: string | null;
  forward_source?: ForwardSource;
  force_european?: boolean;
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
  fit_method?: string | null;
  /** what the fit was made on; null = implied */
  forward_source?: PricedOn | null;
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
  /** params.forward / discount_factor and the quote IVs are on this forward */
  params: MaturityParams;
  forward_source: PricedOn;
  implied_forward: number | null;
  implied_discount_factor: number | null;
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
  kind: "snapshot" | "lookup" | "check" | "fit" | "rates" | "closes";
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
  lookup: NameLookup[] | null;
  check: ChainCheck | null;
  fit: FitSnapshotSummary[] | null;
  rates: RateRun | null;
  closes_missing: string[] | null;      // names LSEG gave no close for on the last session
}

// ---- rate curves ----
/** Which LSEG curve a currency uses, and how to read it. */
export interface RateCurveIn {
  currency: string; label: string;
  ric_pattern: string;                  // "{tenor}" is replaced by each tenor
  tenors: string[];
  quote_field: string; history_field: string;
  compounding: "annual" | "continuous";
  timezone: string; days: number; enabled: boolean; is_default: boolean;
}
export interface RateSnap {
  snap_id: number; curve_id: number;
  snap_ts: string;                      // same clock as option snapshots
  market_ts: string;                    // the same moment in the curve's own time zone
  value_date: string | null;
  source: "live" | "daily"; origin: "manual" | "schedule" | "backfill";
  status: "ok" | "stale" | "failed";    // only ok snaps are ever used
  reason: string | null; n_points: number;
}
export interface CurvePoint { tenor: string; maturity: string; tenor_years: number; quote: number; zero_rate: number }
export interface RateSnapDetail extends RateSnap { points: CurvePoint[] }
export interface RateCurve extends RateCurveIn {
  curve_id: number; name: string;
  in_force: RateSnap | null;            // the newest usable snap
  sessions_old: number | null;          // trading days since its value date
}
export interface BoxPoint { expiry: string; tau: number; n_strikes: number; discount_factor: number; forward: number; spread: number }
/** What one option snap's call/put pairs imply for discounting, over the curve in force then. */
export interface BoxOut {
  name: string; currency: string; snapshot_ts: string; market_ts: string;
  curve_snap_id: number; curve_market_ts: string; curve_source: "live" | "daily";
  suggested: number | null;             // middle of the longer expiries; never applied by itself
  points: BoxPoint[];
}
export interface SpreadPoint { tenor_years: number; spread: number }        // decimal; 0.0043 = 43bp
export interface SpreadMark {
  mark_id: number; currency: string; clearing_house: string;
  applies_from: string; entered_ts: string;                                 // the curve's time zone
  note: string | null; points: SpreadPoint[]; in_force: boolean;
}
export interface RateScheduleRow {
  curve_id: number; name: string; timezone: string; enabled: boolean; days: Day[];
  times: string[];                      // "HH:MM" local to `timezone`
  next_fire_utc: string | null; next_fire_label: string | null;
  last_run: ScheduleRun | null;
}
export interface RateRun {
  curve_id: number; mode: "snap" | "backfill"; status: "ok" | "stale" | "failed"; reason: string | null;
  n_stored: number; n_already: number; snap_id: number | null;
}

/** Dividends tab. Passed through from the carry service (carry_rlhf/service/schemas.py). */
export type DivKind = "announced" | "scheduled" | "projected" | "manual";
export interface CarryDiv { ex_date: string; amount: number; kind: DivKind; fixed: boolean; basis: string }
export interface CarryMarket {
  trade_date: string; market_ts: string;                                   // the snap, New York time
  spot: number | null; currency: string;
  curve_name: string; curve_snap_id: number; curve_market_ts: string; curve_source: "live" | "daily";
  discount_mark_id: number; discount_spread: number;                       // at one year; repo starts here
  spread_later: boolean;                                                   // first marked after this snap
  american: boolean; style_known: boolean;
}
export interface CarryExpiry { expiry: string; T: number }                 // T: the stored business time vols are quoted on
export interface CarrySchedule {
  name: string; start: string; fetched_ts: string | null;                  // start: New York day, dividends go ex after it. UTC; null: never fetched from LSEG
  asked_ts?: string | null;                                                // UTC, when LSEG last answered, changed or not
  dividends: CarryDiv[]; trading_days: string[]; repo: number;             // where repo starts
}
/** What dividends and repo are checked against. */
export interface CarrySnap { name: string; snapshot_ts: string; market: CarryMarket; expiries: CarryExpiry[] }
export interface CarryForward { expiry: string; forward: number; error: number; model: number; n_pairs: number }
/** A curve on a snap: the stock level it starts from, and its forward at every expiry. */
export interface CarryLevel { level: number; forwards: { expiry: string; model: number }[] }
export interface CarryGuess {
  name: string; snapshot_ts: string; level: number; repo: number; repo_error: number;
  dividends: CarryDiv[]; forwards: CarryForward[];
  gaps: { start: string; end: string; paid: number; error: number; n_divs: number }[];
  worst_miss: number;
}
export interface CarryRlhf { status: "not_ready" | "ready"; reason: string | null; repo: number | null; dividends: CarryDiv[] }
export interface CarryVolsIn {
  name: string; snapshot_ts: string; level: number; repo: number; expiry: string; scope: "near" | "full";
  dividends: { ex_date: string; amount: number }[];
}
type Vols = (number | null)[];
export interface CarryVols {
  expiry: string; scope: "near" | "full"; strike: number[]; call_bid: Vols; call_ask: Vols; put_bid: Vols; put_ask: Vols;
  forwards: { expiry: string; model: number; forward: number | null; error: number | null }[];
}
/** Dividends and repo contributed earlier; never changed once saved. */
export interface MarkedDiv { ex_date: string; amount: number; kind: DivKind; lseg_ex_date: string | null; lseg_amount: number | null; edited: boolean }
export type StartedFrom = "lseg" | "forwards" | "rlhf" | "mark" | "manual";
export interface CarryMark {
  mark_id: number; snapshot_ts: string; repo: number; started_from: StartedFrom;     // applies from this snap on
  dividends: MarkedDiv[]; note: string | null; entered_ts: string;
}
export interface CarryMarkIn { repo: number; started_from: StartedFrom; dividends: MarkedDiv[]; note: string }
export interface DivFetch { name: string; status: "new" | "unchanged" | "failed"; detail: string }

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
  status: "queued" | "skipped_busy" | "skipped_closed" | "missed" | "done" | "failed";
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

export interface HeldCall { weight: number; strike: number; expiry: string; live: boolean | null }   // live: not expired by the close
export interface ParentMonth {
  expiry: string;
  status: string | null;          // the fitter's verdict; null: not fitted
  inside: number | null;          // share of quotes inside bid-ask
  miss: number | null;            // RMS distance from the quotes' mid vols, between 5 and 95 delta
  problem: string | null;         // why it can't be used
  used: boolean;                  // the run simulates on it
}

/** A coupled name and what a run would start from: the last close it shares with its parent, a parent fit, its calls. */
export interface CoupledName {
  name: string;
  parent_name: string;
  script: string;
  has_script: boolean;
  last_session: string | null;    // the newest session whose close is out
  close_date: string | null;
  fund_close: number | null;
  parent_close: number | null;
  parent_ts: string | null;       // the parent fit it is coupled to
  parent_fits: string[];          // the ones to pick from, newest first
  months: ParentMonth[];
  book_date: string | null;
  calls: HeldCall[];
  next_sale: string | null;
  holds: string[];                // why it can't run; empty: it can
  notes: string[];
  runs: ReportOut[];              // newest first
}

export interface StrategyScript {
  name: string;
  path: string;
  exists: boolean;
  source: string;                 // the file, or a template when there is none yet
  editable: boolean;              // false when the console is reached through a tunnel
}

export type CoupledRunMode = "preview" | "latest";

export interface StartCall { units: number; strike: number; strike_pct: number; expiry: string; value_pct: number }

export interface CoupledExpiry {
  expiry: string;
  T: number;
  w: number;
  params: number[];               // the coupled name's smile, fitted to the simulated prices
  parent_params: number[];
  fit_rmse_pts: number;
  forward: number;
  forward_check: number;
  points: SmileCurve;
  curve: SmileCurve;
  parent_curve: SmileCurve;
  parent_model: SmileCurve | null;
  marked_forward: number | null;  // from the fund's contributed dividends and repo: what is stored (null: an old run)
}

export interface CoupledSurface {
  name: string;
  parent: string;
  run: string;
  snapshot_ts: string;            // the parent fit's
  close_date: string | null;      // null: a run from before runs started at the close
  stored_ts: string | null;       // the snapshot the surface is stored at
  written: boolean;               // stored as the name's fit (false: a preview)
  spot: number;
  nav0: number;
  price: number;
  fee: number;
  n_paths: number;
  n_nodes: number;
  assumptions: string[];
  start: StartCall[];
  log: Record<string, number | string | boolean | null>[];
  expiries: CoupledExpiry[];
  payouts: { date: string; cash: number; index_units: number }[];   // the fund's contributed dividends paid
}

export type DivRepoKind = "discount" | "repo" | "divs";
export interface RatePoint { tenor_years: number; rate: number }
export interface DivPoint { ex_date: string; amount: number; kind: "announced" | "projected" }
export interface DivRepoVersion {
  version_id: number; as_of: string; entered_ts: string; note: string | null; rates: RatePoint[]; divs: DivPoint[];
}
export interface DivRepoVersionIn { as_of: string; note: string | null; rates?: RatePoint[]; divs?: DivPoint[] }
export interface DivRepoForwardRow {
  expiry: string; T: number | null; tau: number;
  implied_forward: number | null; implied_discount_factor: number | null;
  div_repo_forward: number | null; div_repo_discount_factor: number | null; diff_bp: number | null;
}
export interface DivRepoForward {
  name: string; currency: string | null; forward_source: ForwardSource; snapshot_ts: string | null; spot: number | null;
  versions: Partial<Record<DivRepoKind, number | null>>; error: string | null; rows: DivRepoForwardRow[];
}
