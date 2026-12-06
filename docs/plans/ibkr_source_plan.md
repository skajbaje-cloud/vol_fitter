# IBKR as a second market data source

Status: built on branch `claude/ibkr-source` (2026-12-06), not yet run against a live IB Gateway.

## Why and what

LSEG stays the reference source. IBKR can replace it per name, or be tried first with LSEG
as the fallback. Delayed IBKR data is acceptable: every quote in a batch lags by the same
venue delay, and `snapshot_ts` is stored as the market time (wall clock minus the delay).

The one real difference from LSEG is that IBKR streams at most `IB_MAX_LINES` (100)
contracts at once. A snapshot is therefore split into batches, each internally
simultaneous and each carrying the underlying:

1. **Carry snap** (batch 0, taken first): call/put pairs at the strikes nearest spot across
   every snapped expiry. Strikes per expiry = `CARRY_SNAP_OPTIONS // (2 · n_expiries)`, at
   least 1, with `CARRY_SNAP_OPTIONS = IB_MAX_LINES − 1 = 99` because the underlying uses one
   line. So 5 expiries → 9 strikes (18 options) each; 10 strikes would need 101 lines
   (set `VOL_FITTER_IB_MAX_LINES=101` if the account has more). With more than 49 expiries
   the latest are left out. Same rule for LSEG, so carry data looks the same whichever
   source took it. Feeds carry_rlhf.
2. **Window batches** (1..n): the strike window, whole expiries packed together where they
   fit; an expiry bigger than one batch is split by strike, nearest spot first, so the
   strikes the forward fit uses share its first batch. LSEG takes the window in one batch.

## Forwards

- Window: unchanged `ForwardFitter` per expiry. `maturity_params.batch_spot` records the spot
  in the batch holding each expiry's near-the-money strikes, so F/S stays meaningful when
  expiries were snapped at different moments.
- Carry snap (`pricing/carry_forward.py`): near-the-money strikes pin F but not DF, so DF is
  taken from the window fit (rates don't move within a snapshot) and F is the spread-weighted
  median of `K + (C − P)/DF` — one pair is enough. An expiry the window didn't fit gets F and
  DF from the carry quotes alone (`df_source = 'carry'`, needs two pairs).

## Switching and fallback

- `VOL_FITTER_DATA_SOURCE` (default `lseg`), `names.data_source` per name, `source` per run
  (API `POST /api/snapshots/run`, `scripts/snap_and_price.py --source`).
- `ibkr_then_lseg`: the whole snapshot is re-taken from LSEG when IBKR is unreachable, raises,
  has no mapping, or fails the quality check (`QUALITY_MIN_TWO_SIDED = 0.5` of the window
  quoted both sides, and a spot in the carry snap). Sources are never mixed in one snapshot.
  After a failed connect IBKR is skipped for `IB_DOWN_RETRY_MIN` (10) minutes.
  `snapshots.fallback_reason` says why.

## IBKR contract mapping

`names.ib_contract` (JSON: symbol, secType, exchange, currency, primaryExchange,
opt_exchange, trading_classes). Empty → `snapshot/ib_mapping.py` suggests one from the RIC:
US stocks/ETFs (SMART + primary exchange), HK stocks (SEHK, options on HKFE), and a table for
the indices. **Unconfirmed until the probe runs:** HSCEI symbol, N225 and K200 trading
classes (left open = every class on the exchange, which may include minis), whether IBKR
offers KOSPI 200 options on this account, and HK stock option listings.

## Database (additive; run `python -m vol_fitter.db.init_db` before starting the new code)

- `names`: + `data_source`, `ib_contract`
- `snapshots`: + `source`, `quote_delay_sec`, `two_sided_share`, `fallback_reason`
- `raw_quotes`: + `batch_no`
- `maturity_params`: + `batch_spot`
- new `snapshot_batches`, `carry_quotes`, `carry_maturities`
- `scripts/backfill_carry.py` fills the carry tables for past LSEG snapshots.

## Next

1. Run `scripts/ib_probe.py` with IB Gateway up; fix the mapping table from what it shows.
2. Run both sources side by side on a few names per group for a week; compare fits.
3. Point carry_rlhf's loader at `carry_quotes` / `carry_maturities` (separate repo; not done here).
