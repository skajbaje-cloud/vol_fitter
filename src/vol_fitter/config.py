"""Central configuration: env/credentials loading and tunable hyperparameters.

Every other module reads knobs from here rather than hardcoding constants,
so behavior can be changed in one place.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class MySQLConfig:
    host: str
    port: int
    user: str
    password: str
    database: str

    @classmethod
    def from_env(cls) -> "MySQLConfig":
        return cls(
            host=os.environ.get("VOL_FITTER_MYSQL_HOST", "localhost"),
            port=int(os.environ.get("VOL_FITTER_MYSQL_PORT", "3306")),
            user=os.environ.get("VOL_FITTER_MYSQL_USER", ""),
            password=os.environ.get("VOL_FITTER_MYSQL_PASSWORD", ""),
            database=os.environ.get("VOL_FITTER_MYSQL_DB", "vol_fitter"),
        )


LOG_LEVEL = os.environ.get("VOL_FITTER_LOG_LEVEL", "INFO")

# ---- web ----
_REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIST = Path(os.environ.get("VOL_FITTER_FRONTEND_DIST", _REPO_ROOT / "frontend" / "dist"))

# ---- snapshot hyperparameters ----
MAX_SNAP = 4000                       # largest safe get_data batch (see scripts/batch_probe.py)
UNIVERSE_MAX_AGE_DAYS = 7
# Universe CSV cache: the repo folder (on Google Drive). Drive sync can briefly lock a file;
# UniverseCache then rebuilds from LSEG instead of failing the snapshot.
UNIVERSE_CACHE_DIR = Path(os.environ.get("VOL_FITTER_CACHE_DIR", _REPO_ROOT))
CALL_SD_WINDOW = (-1.0, 4.0)           # std-dev window around spot, calls
PUT_SD_WINDOW = (-4.0, 1.0)            # std-dev window around spot, puts

# 40-day realized vol, requestable directly on any underlying RIC (equity,
# ETF, or index) -- used only to size the std-dev window, not for pricing.
VOL_FIELD = "TR.Volatility40D"

# ---- market data source (docs/plans/ibkr_source_plan.md) ----
# "lseg" | "ibkr" | "ibkr_then_lseg" (IBKR first; the whole snapshot is re-taken from LSEG if IBKR can't connect,
# errors, or fails the quality check). A name's names.data_source overrides this; a manual run can override both.
DATA_SOURCES = ("lseg", "ibkr", "ibkr_then_lseg")
DATA_SOURCE = os.environ.get("VOL_FITTER_DATA_SOURCE", "lseg")

# IB Gateway / TWS connection. Ports: Gateway 4001 live / 4002 paper, TWS 7496 live / 7497 paper.
IB_HOST = os.environ.get("VOL_FITTER_IB_HOST", "127.0.0.1")
IB_PORT = int(os.environ.get("VOL_FITTER_IB_PORT", "4001"))
IB_CLIENT_ID = int(os.environ.get("VOL_FITTER_IB_CLIENT_ID", "17"))
IB_CONNECT_TIMEOUT_SEC = 6.0
IB_MARKET_DATA_TYPE = int(os.environ.get("VOL_FITTER_IB_MARKET_DATA_TYPE", "3"))   # 1 live, 3 delayed (live if subscribed)
# Simultaneous market data lines on the account. Every request batch is the underlying plus at most
# IB_MAX_LINES - 1 options, so all of a batch's quotes are live at the same moment.
IB_MAX_LINES = int(os.environ.get("VOL_FITTER_IB_MAX_LINES", "100"))
IB_QUOTE_MIN_WAIT_SEC = 1.5            # a batch waits at least this long for quotes...
IB_QUOTE_SETTLE_SEC = 1.0              # ...then stops once no new contract has quoted for this long...
IB_QUOTE_MAX_WAIT_SEC = 8.0            # ...or at this limit, whichever comes first
IB_DOWN_RETRY_MIN = 10                 # after IBKR fails to connect, skip it (straight to LSEG) for this long
# Delayed quotes lag the market by the venue's delay; snapshot_ts is the market time (wall clock minus delay).
IB_DELAY_MIN = {"SMART": 15, "CBOE": 15, "NASDAQ": 15, "HKFE": 15, "SEHK": 15, "EUREX": 15, "OSE.JPN": 20, "KSE": 20}
IB_DELAY_MIN_DEFAULT = 15

# Quality check a snapshot must pass before ibkr_then_lseg keeps it: share of the strike window quoted on both
# sides. LSEG's share over 3 days to 2026-12-06: Asia single 0.68, US ETF 0.82, index 0.93, US single 0.95.
QUALITY_MIN_TWO_SIDED = 0.5

# ---- carry snap ----
# One batch, taken first: the underlying plus call/put pairs at the strikes nearest spot across every snapped
# expiry, all quoted at the same moment. Strikes per expiry = CARRY_SNAP_OPTIONS // (2 * n_expiries), at least 1
# (5 expiries -> 9 strikes, 18 options each); with more than CARRY_SNAP_OPTIONS // 2 expiries the latest are left
# out. Feeds carry_rlhf through carry_quotes / carry_maturities. Same rule for both sources, so their data matches.
CARRY_SNAP_OPTIONS = IB_MAX_LINES - 1

# ---- snapshot schedule ----
# The scheduler thread runs inside the web server (uvicorn); VOL_FITTER_SCHEDULER=off disables it.
SCHEDULER_ENABLED = os.environ.get("VOL_FITTER_SCHEDULER", "on").lower() not in ("0", "off", "false", "no")
SCHEDULE_TICK_SEC = 20                 # how often due firings are checked
SCHEDULE_GRACE_MIN = 15                # a firing later than this (server was down) is recorded as missed, not run late
SCHEDULE_MAX_SLOTS = 5                 # snap times per name per day
SCHEDULE_MIN_GAP_MIN = 10              # UI warns when a name's times are closer than this
SCHEDULE_MISSED_LOOKBACK_DAYS = 3      # how far back missed firings are recorded after downtime

# ---- pricing hyperparameters ----
# Strike-selection band for the forward (F) LAD regression stage, in
# abs(log-moneyness) = |ln(K/F_guess)|. None = use every strike available.
# Narrow on purpose: wings add noise without adding information about F.
FORWARD_MONEYNESS_BAND: float | None = 0.05

# DF regression deliberately uses the full strike range (wings included) —
# no band here.

# ---- smile model (per-expiry, delta space) ----
# sigma(z) = atm + skew*z + kappa_put*(z+)^2 + kappa_call*(z-)^2,  z = Phi^-1(forward call delta)
# (with the sigmoid join below: + 2*(kappa_put - kappa_call)*w^2*H(z/w) in place of the kinked wings)
# kappa = far-wing half-convexity on each side; convexity at the money is kappa_put + kappa_call.
#                    sigma_atm  skew  kappa_put  kappa_call
SMILE_LOWER = (0.01, -1.0, -0.5, -0.5)
SMILE_UPPER = (3.00, 1.0, 1.0, 1.0)
SMILE_VOL_FLOOR = 0.01                 # model vol kept above this across the whole delta range
# Width of the smooth join between the call and put wings at z = 0 (see smile/delta_smile.py):
# convexity 2*kappa_call + 2*(kappa_put - kappa_call)*Phi(z/w). One global constant, never fitted,
# stored with every fit as maturity_params.smile_w. 0 = the kinked model used before 2026-11-28.
# 0.7 from the 2026-11-14 width study (one week of data); re-run that study before changing it.
SMILE_SIGMOID_W = 0.7

# ---- bid-ask fit: previous-fit anchor (parameter space) ----
# 0 disables anchoring. Placeholders until calibrated from day-to-day parameter moves.
ANCHOR_LAMBDA = 0.0
ANCHOR_SCALE = (0.01, 0.01, 0.01, 0.01)  # per-parameter "1 unit of move", same order as SMILE_LOWER
ANCHOR_MAX_AGE_DAYS = 5

# ---- joint fit: one objective over all expiries of an underlying (docs/plans/joint_fit_plan.md) ----
#   sum over expiries of (bid-ask walls + floor + positivity)
#   + term pull between adjacent expiries:  lam_T[k] * (p[e+1,k] - p[e,k])^2 / (scale[k]^2 * ln(T[e+1]/T[e]))
#   + group band per expiry:               lam_G[k] * max(|p[e,k] - median_k| - n_sigma * sd_k, 0)^2 / scale[k]^2
# Order of every 4-tuple: sigma_atm, skew, kappa_put, kappa_call.
FIT_METHOD = "joint"                            # "joint" | "independent"
JOINT_SCALE = (0.01, 0.01, 0.01, 0.01)          # "one unit of move" per parameter (1 vol point)
JOINT_LAM_TERM = (1e-4, 1e-3, 1e-3, 1e-3)       # atm deliberately weak
JOINT_MIN_DLNT = 0.01                           # floor on ln(T2/T1) between adjacent expiries

# Group reference = yesterday's marks of the name's group: per T bucket (years), over names
# (one value per name: its median in the bucket), the median and robust sd (1.4826 * MAD).
#  - start: every expiry starts at the median (sigma_atm from its own near-the-money quotes);
#  - band:  no cost within GROUP_BAND_NSIGMA sd of the median, quadratic beyond. Catches wings the
#           quotes leave to noise (e.g. a few tight near-ATM mids extrapolated into the wing).
GROUP_LOOKBACK_DAYS = 5                         # "yesterday" = each name's latest fit before the snapshot's day
GROUP_MIN_NAMES = 4                             # fewer names in a bucket -> all groups
GROUP_MIN_INSIDE = 0.8                          # only marks from fits with at least this share inside
GROUP_T_EDGES = (0.0, 1 / 12, 0.25, 0.5, 1.0, 100.0)
GROUP_BAND_NSIGMA = 2.0
GROUP_BAND_LAMBDA = (0.0, 0.0, 1e-3, 1e-3)      # kappas only; set skew > 0 to band it too. 1e-3..1e-1 all fix 2202.HK; weakest kept

IV_SOLVER_MIN_TOTAL_STDEV = 1e-7      # bisection bracket lower bound on sigma*sqrt(T)
IV_SOLVER_MAX_TOTAL_STDEV = 10.0       # bisection bracket upper bound on sigma*sqrt(T), expanded if needed
IV_SOLVER_BISECTION_ITERS = 40
IV_SOLVER_HALLEY_ITERS = 4
