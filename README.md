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
quotes.

## Layout

| Package | What it does |
|---|---|
| `vol_fitter.snapshot` | Point-in-time option chain snapshots from LSEG (universe cache, std-dev window, batching/retries). |
| `vol_fitter.pricing` | Per-maturity forward/discount-factor (robust LAD regression on put-call parity) and Black-76 price/implied-vol/Greeks (vectorized, Jäckel-style OTM reduction for the IV solve). |
| `vol_fitter.american` | American options in the fits, for names with Force European off: forwards with early exercise taken out, and vols from a binomial tree, on the contributed dividends and repo. |
| `vol_fitter.db` | MySQL schema (`names`, `snapshots`, `raw_quotes`, `maturity_params`, `master_params`) and a thin SQLAlchemy Core repository. |
| `vol_fitter.smile` | The per-expiry smile `sigma(z) = atm + skew·z + kappa_put·(z+)² + kappa_call·(z−)²`, `z = Φ⁻¹(forward call delta)`, and its input frame. |
| `vol_fitter.bidask_fit` | Fits any vol model inside bid-ask (exponential walls, outlier classification). Model-agnostic. |
| `vol_fitter.joint_fit` | All expiries of an underlying in one objective: bid-ask walls per expiry, a term pull between adjacent expiries, and a 2σ band around yesterday's group median (started from that median). See `docs/plans/joint_fit_plan.md`. |
| `vol_fitter.coupling` | Joint law of the underlying across monthly expiries from the fitted smiles: market marginals, NIG conditional steps with a martingale drift, per-step W1 calibration. See `docs/plans/covered_call_coupling_plan.md`. |
| `vol_fitter.orchestration` | `run_snapshot()`: snap → price → persist one underlying; `run_fit()`: fit a stored snapshot (`method="joint"` by default, `"independent"` available). Shared by the CLI and the web console. |
| `vol_fitter.web` | FastAPI app: REST API under `/api` plus the built frontend, on one port. |

## Scripts

| File | What it does |
|---|---|
| `scripts/batch_probe.py` | Finds the largest `get_data` batch that works for a chain. Run once per chain. |
| `scripts/snap_and_price.py` | Snaps a live chain, prices it (forwards, implied vol, Greeks), persists everything to MySQL. |
| `scripts/publish_excel_contract.py` | Creates or refreshes the read-only `xl_*` views the SnM workbook loads (fits, rates, repos, calendars). The only way to change them: edit `db/excel_contract.py`, then run this. |
| `scripts/coupling_study.py` | Fits the multi-expiry coupling to one snapshot's monthlies (variants A: fixed skew, B: state-dependent skew); per-step CSVs, run comparison and smile/surface plots under `out/coupling/`. Read-only. |
| `scripts/close_probe.py` | Prints LSEG's candidate closing-price fields side by side, to pick `CLOSE_FIELD`. Writes nothing. |
| `scripts/mask_bench.py` | Masking test bench: hides well-quoted wings, refits, and scores how well each fit method recovers them. Read-only. |

```
python scripts/snap_and_price.py --underlying .STOXX50E
```

Pass `--chain-ric` the first time you use a new underlying; after that it's
looked up from the `names` table.

## Web console

React + Plotly frontend in `frontend/`, served by FastAPI. Main tabs:

- **Plots**: smiles vs 1 − call Δ, strike or moneyness; overlay and diff
  series. The Grid view shows every expiry of one snapshot, or one expiry
  across names.
- **Lab**: drag the smile model's parameters against the quotes, the
  bid–ask spline curvature study, and fitted parameters vs T.
- **Underlyings**: one row per name to register, snapshot, schedule, fit and
  delete. Delete is soft: the data is kept, and adding the RIC again brings
  it back. Scheduled snaps are skipped while the exchange is closed (holidays,
  half-days, lunch breaks); **Snap** still works at any time.
- **Rates**: the SOFR zero curve snapped from LSEG, and the discounting spread
  you mark over it from index box spreads.
- **Dividends** (US names only; other markets are greyed out until their
  trading days are built): get a name's dividends from LSEG, or type them in, and
  contribute them with a repo; no snapshot, rate curve or spread is needed.
  The latest contribution is then checked against the latest snapshot, on
  sliders under its call and put vols, and fitted to its implied forwards.
  A contribution applies from the name's latest snapshot on. Excel uses it,
  and so do fits of names priced as American (Force European off, on the
  Underlyings tab). Needs the carry service from the
  carry_rlhf project running (`python -m carry_rlhf.service`).
- **Coupled**: ETFs whose surface is modelled from a parent's fit by a strategy
  script (`strategies/<name>.py`), from the last close of both. Get closes,
  pick the parent fit, run; a fund with anything missing is on hold and says
  why. See `docs/plans/coupled_production_plan.md`.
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
