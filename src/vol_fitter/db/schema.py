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
    Column("created_ts", DateTime),
    Column("deleted_ts", DateTime),          # soft delete: hidden everywhere, data kept; re-registering revives it
    Column("data_source", String(16)),       # lseg | ibkr | ibkr_then_lseg; NULL = config.DATA_SOURCE
    Column("ib_contract", String(255)),      # IBKR spec as JSON (snapshot/ib_mapping.py); NULL = suggested from the RIC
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
    Column("source", String(8)),             # lseg | ibkr (NULL = lseg, before sources existed)
    Column("quote_delay_sec", Integer),      # delayed data: snapshot_ts = market time = wall clock - this
    Column("two_sided_share", DOUBLE),       # share of the strike window quoted on both sides
    Column("fallback_reason", String(255)),  # why an earlier source in the order was passed over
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
    Column("batch_no", SmallInteger),        # request batch (snapshot_batches); NULL before batching existed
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
    Column("batch_spot", DOUBLE),              # spot in the batch that holds the expiry's near-the-money strikes
    # Per-expiry smile fit (bidask_fit + DeltaSmileModel); NULL until fitted.
    Column("sigma_atm", DOUBLE),
    Column("skew", DOUBLE),
    Column("kappa_call", DOUBLE),
    Column("kappa_put", DOUBLE),
    Column("smile_w", DOUBLE),                 # sigmoid width the smile was fitted with (NULL = 0, kinked model)
    Column("smile_fit_rmse", DOUBLE),          # RMS(model - mid) over two-sided quotes, vol units
    Column("smile_quality_flag", String(8)),   # ok | failed | miss (some model_miss quotes)
    Column("fit_status", String(16)),
    Column("fit_objective", DOUBLE),
    Column("n_fit_quotes", Integer),
    Column("pct_inside", DOUBLE),
    Column("n_outliers", Integer),
    Column("refit", Boolean),
    Column("anchor_snapshot_ts", DateTime),    # previous fit used as anchor/warm start (NULL = none)
    Column("anchor_lambda", DOUBLE),           # lambda after any guard back-off
    Column("fit_method", String(16)),          # joint | independent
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
    Column("status", String(16), nullable=False),             # queued | skipped_busy | missed | done | failed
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

app_settings = Table(
    "app_settings",
    metadata,
    Column("key", String(64), primary_key=True),
    Column("value", String(255)),
)


# ---- request batches and the carry snap (docs/plans/ibkr_source_plan.md) ----

snapshot_batches = Table(
    "snapshot_batches",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("name_id", Integer, ForeignKey("names.name_id"), nullable=False),
    Column("snapshot_ts", DateTime, nullable=False),
    Column("batch_no", SmallInteger, nullable=False),   # 0 = carry snap, 1.. = window batches in the order taken
    Column("kind", String(8)),                          # carry | window
    Column("wall_ts", DateTime),
    Column("effective_ts", DateTime),                   # market time the quotes show
    Column("spot", DOUBLE),
    Column("n_contracts", Integer),
    Column("n_two_sided", Integer),
    UniqueConstraint("name_id", "snapshot_ts", "batch_no", name="uq_snapshot_batches_name_ts_no"),
)

# The carry snap's bid/ask: call/put pairs near the money across expiries, all from one moment. Input to carry_rlhf.
carry_quotes = Table(
    "carry_quotes",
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
    UniqueConstraint("name_id", "snapshot_ts", "instrument", name="uq_carry_quotes_name_ts_instrument"),
)

# Forward per expiry from the carry snap (pricing/carry_forward.py), against the carry snap's spot.
carry_maturities = Table(
    "carry_maturities",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("name_id", Integer, ForeignKey("names.name_id"), nullable=False),
    Column("snapshot_ts", DateTime, nullable=False),
    Column("expiry_date", Date, nullable=False),
    Column("T", DOUBLE),
    Column("spot", DOUBLE),
    Column("forward", DOUBLE),
    Column("discount_factor", DOUBLE),
    Column("df_source", String(8)),                     # window (DF from the window fit) | carry (fitted here)
    Column("n_pairs", Integer),
    Column("forward_resid", DOUBLE),
    UniqueConstraint("name_id", "snapshot_ts", "expiry_date", name="uq_carry_maturities_name_ts_expiry"),
)
