"""SQLAlchemy Core table definitions for the vol_fitter MySQL database.

Pure schema (data shape), no connection/session logic here — see engine.py
and repository.py for that.
"""
from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    SmallInteger,
    String,
    Table,
    Time,
    UniqueConstraint,
)

metadata = MetaData()

# MySQL has no native DOUBLE-precision float distinct from FLOAT via the
# generic SQLAlchemy type in all dialects, so use Float(53) uniformly for
# "double precision" columns.
DOUBLE = Float(53)

names = Table(
    "names",
    metadata,
    Column("name_id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(32), unique=True, nullable=False),
    Column("chain_ric", String(64)),
    Column("display_name", String(128)),
    Column("active", Boolean, default=True),
    Column("group_name", String(32)),        # free-form tag for bulk selection, e.g. "US index"
    Column("expiry_filter", String(16)),     # "all" (default) | "monthly": which listed expiries to snap
    Column("timezone", String(64)),          # IANA zone the schedule's local times are in; NULL = never fires
    Column("parent_name", String(32)),       # coupled: its surface is modelled from this name's latest fit by its
                                             # strategy script (strategies/<name>.py), not fitted to quotes
    Column("currency", String(3)),           # ISO code; picks the discount curve a div repo forward uses
    Column("forward_source", String(16)),    # what fits use: NULL / "implied" (put-call parity) | "div_repo"
    Column("exercise_style", String(1)),     # "A" | "E", from LSEG at the first snap; NULL = not known yet
    Column("force_european", Boolean),       # fits price every option as European: NULL / 1 = yes; 0 = by exercise_style
    Column("created_ts", DateTime),
    Column("deleted_ts", DateTime),          # soft delete: hidden everywhere, data kept; re-registering revives it
)

snapshots = Table(
    "snapshots",
    metadata,
    Column("name_id", Integer, ForeignKey("names.name_id"), nullable=False),
    Column("snapshot_ts", DateTime, nullable=False),
    Column("spot", DOUBLE),
    Column("universe_size", Integer),
    Column("window_size", Integer),
    Column("snap_duration_sec", DOUBLE),
    Column("status", String(16)),
    UniqueConstraint("name_id", "snapshot_ts", name="uq_snapshots_name_ts"),
)

raw_quotes = Table(
    "raw_quotes",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("name_id", Integer, ForeignKey("names.name_id"), nullable=False),
    Column("snapshot_ts", DateTime, nullable=False),
    Column("instrument", String(32), nullable=False),
    Column("strike", DOUBLE),
    Column("expiry_date", Date),
    Column("T", DOUBLE),
    Column("is_call", Boolean),
    Column("bid", DOUBLE),
    Column("ask", DOUBLE),
    Column("bid_iv", DOUBLE),
    Column("ask_iv", DOUBLE),
    Column("bid_delta", DOUBLE),
    Column("ask_delta", DOUBLE),
    Column("bid_gamma", DOUBLE),
    Column("ask_gamma", DOUBLE),
    Column("bid_vega", DOUBLE),
    Column("ask_vega", DOUBLE),
    Column("bid_theta", DOUBLE),
    Column("ask_theta", DOUBLE),
    Column("bid_rho", DOUBLE),
    Column("ask_rho", DOUBLE),
    UniqueConstraint("name_id", "snapshot_ts", "instrument", name="uq_raw_quotes_name_ts_instrument"),
)

maturity_params = Table(
    "maturity_params",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("name_id", Integer, ForeignKey("names.name_id"), nullable=False),
    Column("snapshot_ts", DateTime, nullable=False),
    Column("expiry_date", Date, nullable=False),
    Column("T", DOUBLE),
    Column("forward", DOUBLE),
    Column("discount_factor", DOUBLE),
    Column("n_strikes_forward", Integer),
    Column("n_strikes_df", Integer),
    Column("forward_fit_resid", DOUBLE),
    Column("df_fit_resid", DOUBLE),
    # Per-expiry smile fit (bidask_fit + DeltaSmileModel); NULL until fitted.
    Column("sigma_atm", DOUBLE),
    Column("skew", DOUBLE),
    Column("kappa_call", DOUBLE),
    Column("kappa_put", DOUBLE),
    Column("smile_w", DOUBLE),                 # sigmoid width the smile was fitted with (NULL = 0, kinked model)
    Column("smile_fit_rmse", DOUBLE),          # RMS(model - mid) over two-sided quotes, vol units
    Column("smile_quality_flag", String(8)),   # ok | miss (some model_miss quotes) | failed | unsolved (no convergence)
    Column("fit_status", String(16)),
    Column("fit_objective", DOUBLE),
    Column("n_fit_quotes", Integer),
    Column("pct_inside", DOUBLE),
    Column("n_outliers", Integer),
    Column("refit", Boolean),
    Column("anchor_snapshot_ts", DateTime),    # previous fit used as anchor/warm start (NULL = none)
    Column("anchor_lambda", DOUBLE),           # lambda after any guard back-off
    Column("fit_method", String(16)),          # joint | independent | coupled
    Column("forward_source", String(16)),      # forward the fit was made on: NULL = implied | "div_repo" | "american" | "marked"
    Column("fit_forward", DOUBLE),             # that forward and discount factor when the source isn't implied; the
    Column("fit_discount_factor", DOUBLE),     # smile is written on them (NULL = forward / discount_factor above)
    Column("fit_ts", DateTime),
    UniqueConstraint("name_id", "snapshot_ts", "expiry_date", name="uq_maturity_params_name_ts_expiry"),
)

fit_quotes = Table(
    "fit_quotes",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("name_id", Integer, ForeignKey("names.name_id"), nullable=False),
    Column("snapshot_ts", DateTime, nullable=False),
    Column("instrument", String(32), nullable=False),
    Column("expiry_date", Date),
    Column("delta", DOUBLE),                   # forward call-equivalent delta the model was evaluated at
    Column("model_iv", DOUBLE),
    Column("u", DOUBLE),                       # (model - mid) / half-spread; NULL if one-sided
    Column("v_ask", DOUBLE),
    Column("v_bid", DOUBLE),
    Column("x_capped", Boolean),
    Column("inside", Boolean),
    Column("classification", String(16)),      # ok | outlier | model_miss | isolated | dropped
    Column("excluded", Boolean),
    UniqueConstraint("name_id", "snapshot_ts", "instrument", name="uq_fit_quotes_name_ts_instrument"),
)

master_params = Table(
    "master_params",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("name_id", Integer, ForeignKey("names.name_id"), nullable=False),
    Column("snapshot_ts", DateTime, nullable=False),
    # Phase 2/3 (name-level master surface) columns: nullable, unpopulated for now.
    Column("vol_level", DOUBLE),
    Column("term_structure", DOUBLE),
    Column("skew_level", DOUBLE),
    Column("kappa_call_level", DOUBLE),
    Column("kappa_put_level", DOUBLE),
    Column("fit_rmse", DOUBLE),
    UniqueConstraint("name_id", "snapshot_ts", name="uq_master_params_name_ts"),
)

# ---- snapshot schedule ----

snap_schedules = Table(
    "snap_schedules",
    metadata,
    Column("name_id", Integer, ForeignKey("names.name_id"), primary_key=True),
    Column("days", SmallInteger, nullable=False, default=31),   # bitmask Mon=1 .. Sun=64; 31 = Mon-Fri
    Column("enabled", Boolean, nullable=False, default=True),
    Column("updated_ts", DateTime),
)

snap_slots = Table(
    "snap_slots",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name_id", Integer, ForeignKey("names.name_id"), nullable=False),
    Column("local_time", Time, nullable=False),               # wall-clock time in names.timezone
    UniqueConstraint("name_id", "local_time", name="uq_snap_slots_name_time"),
)

schedule_runs = Table(
    "schedule_runs",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("name_id", Integer, ForeignKey("names.name_id"), nullable=False),
    Column("scheduled_for_utc", DateTime, nullable=False),
    Column("local_label", String(32)),                        # e.g. "15:45 EST", as the user set it
    Column("status", String(16), nullable=False),             # queued | skipped_busy | skipped_closed | missed | done | failed
    Column("job_id", Integer),
    Column("reason", String(255)),
    Column("created_ts", DateTime),
    # The guard against double-firing: a firing is claimed by inserting this row.
    UniqueConstraint("name_id", "scheduled_for_utc", name="uq_schedule_runs_name_time"),
)

# ---- smile dynamics (vol_fitter.dynamics) ----
# One row per name group per estimation run (scripts/estimate_dynamics.py); the current mark of a group is
# its newest row. group_name "ALL" is the pooled fallback. A pruned coefficient is 0 with a NULL se.
dynamics_coefs = Table(
    "dynamics_coefs",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("group_name", String(32), nullable=False),
    Column("created_ts", DateTime, nullable=False),
    Column("lam_a", DOUBLE, nullable=False),      # d atm  = lam_a * skew * u + del_a * u^2
    Column("lam_a_se", DOUBLE),
    Column("del_a", DOUBLE, nullable=False),
    Column("del_a_se", DOUBLE),
    Column("lam_s", DOUBLE, nullable=False),      # d skew = lam_s * (kappa_put + kappa_call) * u
    Column("lam_s_se", DOUBLE),
    Column("nu_c", DOUBLE, nullable=False),       # d kappa_call = nu_c * u
    Column("nu_c_se", DOUBLE),
    Column("nu_p", DOUBLE, nullable=False),       # d kappa_put  = nu_p * u
    Column("nu_p_se", DOUBLE),
    Column("n_changes", Integer),
    Column("n_names", Integer),
    Column("n_clusters", Integer),
    Column("window_start", DateTime),
    Column("window_end", DateTime),
    Column("smile_w", DOUBLE),                    # sigmoid width of the fits it was estimated on
    Column("p_max", DOUBLE),                      # pruning threshold used
    UniqueConstraint("group_name", "created_ts", name="uq_dynamics_coefs_group_ts"),
)

# ---- div repo: discount rates by currency, repo rates and dividends by name, versioned ----
# A forward is never stored: it is built when needed from a snapshot's own spot and the newest version of each
# as of that snapshot's date (vol_fitter.div_repo). Every save is a new version; old versions are kept.
#   drift b(t) = r(t) + repo(t);  F(T) = S e^{b(T)T} - sum_{t_i<=T} D_i e^{b(T)T - b(t_i)t_i};  DF(T) = e^{-r(T)T}
div_repo_versions = Table(
    "div_repo_versions",
    metadata,
    Column("version_id", Integer, primary_key=True, autoincrement=True),
    Column("kind", String(16), nullable=False),        # discount | repo | divs
    Column("currency", String(3)),                      # kind discount
    Column("name_id", Integer, ForeignKey("names.name_id")),   # kinds repo, divs
    Column("as_of", Date, nullable=False),             # applies to snapshots on or after this date
    Column("entered_ts", DateTime, nullable=False),
    Column("note", String(255)),
)

discount_rates = Table(
    "discount_rates",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("version_id", Integer, ForeignKey("div_repo_versions.version_id"), nullable=False),
    Column("tenor_years", DOUBLE, nullable=False),      # ACT/365
    Column("rate", DOUBLE, nullable=False),             # zero rate, continuously compounded
    UniqueConstraint("version_id", "tenor_years", name="uq_discount_rates_version_tenor"),
)

repo_rates = Table(
    "repo_rates",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("version_id", Integer, ForeignKey("div_repo_versions.version_id"), nullable=False),
    Column("tenor_years", DOUBLE, nullable=False),      # ACT/365
    Column("rate", DOUBLE, nullable=False),             # financing over the discount rate, continuously compounded
    UniqueConstraint("version_id", "tenor_years", name="uq_repo_rates_version_tenor"),
)

divs = Table(
    "divs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("version_id", Integer, ForeignKey("div_repo_versions.version_id"), nullable=False),
    Column("ex_date", Date, nullable=False),
    Column("amount", DOUBLE, nullable=False),           # cash per share, the name's currency
    Column("kind", String(16), nullable=False),         # announced | projected
)

app_settings = Table(
    "app_settings",
    metadata,
    Column("key", String(64), primary_key=True),
    Column("value", String(255)),
)

# ---- Excel contract (vol_fitter.db.excel_contract) ----
# Reference data (xl_ref_*) the SnM workbook needs to rebuild business-day T and pick curves, written by
# scripts/publish_excel_contract.py from pricing/business_time.py. Read only through the xl_* views.
xl_ref_zone_map = Table(
    "xl_ref_zone_map",
    metadata,
    Column("timezone", String(64), primary_key=True),
    Column("calendar", String(16), nullable=False),   # exchange_calendars code, or "weekdays"
    Column("ccy", String(3)),                         # option currency of names listed in that zone
)

xl_ref_calendars = Table(
    "xl_ref_calendars",
    metadata,
    Column("calendar", String(16), primary_key=True),
    Column("sessions_per_year", DOUBLE, nullable=False),
    Column("last_session", Date),                     # Mon-Fri is counted past this date
)

xl_ref_holidays = Table(
    "xl_ref_holidays",
    metadata,
    Column("calendar", String(16), primary_key=True),
    Column("holiday_date", Date, primary_key=True),   # a weekday that is not a trading session
)
