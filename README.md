# vol_fitter

Delta-space implied vol surface fitter, fed by LSEG Workspace chain
snapshots, persisted to MySQL. Three foundation libraries (snapshot,
pricing, database) come before any smile/surface fitting — see
`src/vol_fitter/`.

## Setup (Anaconda Prompt)

```
conda create -n vol_fitter python=3.12 -y
conda activate vol_fitter
cd /d "G:\My Drive\SK work\Trading\Vol Fitter\vol_fitter"
pip install -e .
copy .env.example .env   REM then fill in your local MySQL credentials
python -m vol_fitter.db.init_db   REM creates the database + tables
```

LSEG Workspace must be running and signed in for anything that snaps live
quotes from LSEG.

Quotes can also come from Interactive Brokers (`pip install -e .[ibkr]`, IB
Gateway or TWS running with the API enabled). `VOL_FITTER_DATA_SOURCE` picks
`lseg`, `ibkr` or `ibkr_then_lseg` (IBKR first, the whole snapshot re-taken from
LSEG when IBKR can't connect, errors, or quotes less than half the window); each
name can override it on the Underlyings page, and a run can override both. IBKR
streams at most `VOL_FITTER_IB_MAX_LINES` contracts at once, so a snapshot is a
carry snap (underlying + call/put pairs near the money across expiries, one
batch, feeds carry_rlhf through `carry_quotes`/`carry_maturities`) followed by
window batches that each carry the underlying. See `docs/plans/ibkr_source_plan.md`.
After pulling this, run `python -m vol_fitter.db.init_db` once (adds columns and tables).

## Layout

| Package | What it does |
|---|---|
| `vol_fitter.snapshot` | Point-in-time option chain snapshots from LSEG or IBKR (`sources/`), universe cache, std-dev window, carry snap and request batches, source fallback. |
| `vol_fitter.pricing` | Per-maturity forward/discount-factor (robust LAD regression on put-call parity) and Black-76 price/implied-vol/Greeks (vectorized, Jäckel-style OTM reduction for the IV solve). |
| `vol_fitter.db` | MySQL schema (`names`, `snapshots`, `raw_quotes`, `maturity_params`, `master_params`) and a thin SQLAlchemy Core repository. |
| `vol_fitter.smile` | The per-expiry smile `sigma(z) = atm + skew·z + kappa_put·(z+)² + kappa_call·(z−)²`, `z = Φ⁻¹(forward call delta)`, and its input frame. |
| `vol_fitter.bidask_fit` | Fits any vol model inside bid-ask (exponential walls, outlier classification). Model-agnostic. |
| `vol_fitter.joint_fit` | All expiries of an underlying in one objective: bid-ask walls per expiry, a term pull between adjacent expiries, and a 2σ band around yesterday's group median (started from that median). See `docs/plans/joint_fit_plan.md`. |
| `vol_fitter.orchestration` | `run_snapshot()`: snap → price → persist one underlying; `run_fit()`: fit a stored snapshot (`method="joint"` by default, `"independent"` available). Shared by the CLI and the web console. |
| `vol_fitter.web` | FastAPI app: REST API under `/api` plus the built frontend, on one port. |

## Scripts

| File | What it does |
|---|---|
| `scripts/batch_probe.py` | Finds the largest `get_data` batch that works for a chain. Run once per chain. |
| `scripts/snap_and_price.py` | Snaps a live chain, prices it (forwards, implied vol, Greeks), persists everything to MySQL. |
| `scripts/ib_probe.py` | Takes the same snapshot through IBKR and LSEG for one name per venue and compares coverage, timing and mids. Writes nothing. |
| `scripts/backfill_carry.py` | Fills `carry_quotes`/`carry_maturities` for snapshots taken before the carry snap existed. Dry run unless `--write`. |
| `scripts/mask_bench.py` | Masking test bench: hides well-quoted wings, refits, and scores how well each fit method recovers them. Read-only. |

```
python scripts/snap_and_price.py --underlying .STOXX50E
```

Pass `--chain-ric` the first time you use a new underlying; after that it's
looked up from the `names` table.

## Web console

React + Plotly frontend in `frontend/`, served by FastAPI. Four tabs:

- **Plots**: smiles vs 1 − call Δ, strike or moneyness; overlay and diff
  series. The Grid view shows every expiry of one snapshot, or one expiry
  across names.
- **Lab**: drag the smile model's parameters against the quotes, the
  bid–ask spline curvature study, and fitted parameters vs T.
- **Underlyings**: one row per name to register, snapshot, schedule, fit and
  delete. Delete is soft: the data is kept, and adding the RIC again brings
  it back.
- **Logs**: recent server log lines (in memory, cleared on restart).

Because the repo lives on Google Drive (which can't hold `node_modules`),
npm/TypeScript/Vite run from a local toolchain under `~\.vol_fitter\` via
`frontend/toolchain.py`; only the small `frontend/dist/` build lands in the
repo. Node.js must be installed.

```
python frontend/toolchain.py build                  # one-off; re-run after frontend changes
uvicorn vol_fitter.web.app:app --port 8000          # then open http://localhost:8000
```

For frontend work with hot reload, run the uvicorn command above plus
`python frontend/toolchain.py dev` and open http://localhost:5173 (Vite
proxies `/api` to :8000).

Everything is one process on one port, so exposing it later is
`cloudflared tunnel --url http://localhost:8000`. There's no
authentication yet — add some before putting it on a public tunnel.

## Tests

```
pytest
```

Pricing-library tests (`robust_regression`, `forward_fitter`,
`black76_pricer`) use synthetic data only. `test_repository.py` and
`test_web_api.py` run against a disposable local `<db>_test` MySQL database
(the web tests use a fake snapshot runner, never LSEG) and are skipped
automatically if MySQL isn't reachable.
