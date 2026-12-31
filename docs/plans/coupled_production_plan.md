# Coupled ETFs in production

Status: **built on `claude/blissful-hopper-wxp4p8`, not merged, not in the live database.** Follows `gpiq_surface_plan.md`.

A coupled ETF's surface is modelled: its strategy script runs on simulated paths of the parent it trades options on.
GPIQ (parent QQQ) is the first; later funds use the parent they actually trade (NDX for QQQI, SPX for SPYI), never a proxy.

## A run

1. **Start.** The last close the fund and its parent both have (`closes`, from LSEG with *Get closes*). All dates are New
   York's, whatever the PC's clock says.
2. **Parent smiles.** The parent fit you pick (its newest by default). Its smile parameters are used unchanged; only the
   spot is the close's.
3. **Carry.** Forwards and discounting of both names come from the dividends and repo contributed on the Dividends tab,
   the SOFR curve and the marked spread, as of that close.
4. **Calls.** The ones in the script that are open at the close, then a simulated sale on every later date of the rule.
5. **Result.** Stored as the fund's fit on its own newest snapshot of the close's day, or at the close (16:00 New York)
   if it has none. `fit_method = 'coupled'`, `forward_source = 'marked'`. Files go to `out/coupled/<name>/`.

Nothing is filled in. A run is **on hold**, with the reason in the table, when any of these is missing or wrong: a shared
close, the parent's fit, the script or its `book_date`, a sale since `book_date`, dividends and repo, a rate curve, or
enough parent monthlies in a row.

## The script: one file per fund

`strategies/<name>.py` subclasses `CoveredCall`. What you update:

| Line | Meaning |
|---|---|
| `calls` | `Call(weight, strike, maturity)`. Weight: notional at the parent's price over the stock holding, negative for a short. Strike: the parent's dollars. |
| `book_date` | The day the calls are complete up to. A sale after it that has already happened holds the run. |
| `sell`, `every`, `weeks`, `strike` | The rule for later sales. `strike` is a fraction of the parent's price on the day. |
| `fee` | Expense ratio per year. |

A fund that sells differently overrides `trade_dates` or `trade` in its own file.

## Which parent expiries are used

Tight quotes make the fitter mark good smiles as failed, so its verdict doesn't decide. A monthly is used if the fit
converged and its average (RMS) miss is at most 0.5 vol points (`COUPLED_MAX_MISS`). The Coupled tab shows each one's miss.
**To check on live data:** QQQ's real misses, before trusting the 0.5.

## Database

One new table, `closes` (name, session date, close). No existing table changes.

## Going live

1. `python scripts/close_probe.py` on the Workspace PC: check which LSEG field is the official close, and set `CLOSE_FIELD`
   if it isn't `TRDPRC_1`.
2. `python -m vol_fitter.db.init_db`: adds `closes`.
3. Merge, build the frontend, restart the console.
4. `python scripts/publish_excel_contract.py`: the views now read a coupled fund's own forward.
5. Underlyings: set GPIQ's *Coupled to* to QQQ. Dividends: contribute QQQ (GPIQ is marked).
6. Coupled: enter GPIQ's calls and `book_date`, *Get closes*, *Preview*, then *Run*.

## Adding a fund

Register it and its parent in Underlyings, couple them, contribute dividends and repo for both, then open it on the Coupled
tab: it starts from a template script.

## Later

- The GPIQ tab stays until the clean-up pass.
- Runs are started by hand; no schedule yet.
