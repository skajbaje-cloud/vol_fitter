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
   if it has none. `fit_method = 'coupled'`, `forward_source = 'marked'`. Files go to `out/coupled/<name>/`. A run replaces
   the whole fit there: an expiry it doesn't cover is left without one, never with an earlier run's.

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
| `drop_first_month` | `True` leaves out a parent monthly less than a month away (below). Off by default. |

A fund that sells differently overrides `trade_dates` or `trade` in its own file.

## Which parent expiries are used

Tight quotes make the fitter mark good smiles as failed, so its verdict doesn't decide. A monthly is used if the fit
converged and its average (RMS) miss, over quotes between 5 and 95 delta (`COUPLED_MISS_DELTAS`), is at most 1 vol point
(`COUPLED_MAX_MISS`). The Coupled tab shows each one's miss.

Settled with the user on 2026-12-31 from QQQ's six fits of 29-30 December: over every quote January misses by 3.8-5.3, from
puts worth cents, though it is good near the money; between 5 and 95 delta the first six monthlies miss by 0.53-0.80.

## The shape of a month's move

Every month of the paths moves with one shape (the skew and kurtosis of a NIG law); only its size is fitted month by
month. The shape is read from the parent's smile **one month from the close**, interpolated between the monthlies either
side of it, or the first monthly's smile when none is nearer. Before, it was read from the first monthly however near: QQQ's
two-week smile of 15 January gave almost no upside tail, and the paths missed QQQ's February to May smiles by 2.4-3.1 vol
points (RMS, 2 to 98 delta).

`drop_first_month = True` takes the first monthly out altogether when it is less than a month away: it isn't checked, the
coupling starts at the monthly after it, the shape comes from that one, and the fund gets no surface there. Its place still
counts in `surface_expiries`, so the last expiry stays the same. Calls the fund holds that expire before then are valued on
the next monthly's smile.

On the 30 December 2026 close (200,000 paths), QQQ's miss on the paths by month, in vol points:

| QQQ's fit, New York time | | Jan | Feb | Mar | Apr | May |
|---|---|---|---|---|---|---|
| 12:25 | before | 1.4 | 3.1 | 3.1 | 2.5 | 2.4 |
| | one month | 0.8 | 1.9 | 2.3 | 1.8 | 1.8 |
| | one month, January dropped | - | 1.0 | 1.7 | 0.4 | 0.6 |
| 15:18 | before, and one month | fails: January's put wing folds over | | | | |
| | one month, January dropped | - | 0.5 | 1.2 | 1.1 | 1.4 |

## Database

One new table, `closes` (name, session date, close). No existing table changes.

## Going live

On the Workspace PC. *Main folder*: the one the live console runs from. `pip install -e .` points there, so `python -m
vol_fitter...` runs the main folder's code whatever folder you are in: the table can be added only after the merge.
Steps marked **OK** wait for the user's yes.

Before the merge, in a worktree of the branch; the live database is only read:

1. `python scripts/close_probe.py`, Workspace signed in. Compare its columns with official closes for GPIQ.O and QQQ.O. If
   the match isn't `TRDPRC_1`, change `CLOSE_FIELD` in `src/vol_fitter/config.py` on the branch.
2. QQQ's real misses: for its newest fits, list what `etf.parent.parent_months` and `usable_months` make of them. A run
   needs 6 usable monthlies in a row, and one more if the calls run past the sixth. The limit is settled (above).
3. `pytest`, with the main folder's `.env` settings in the environment. Without them the database tests are skipped, not
   failed: check none are. `test_rate_schedule.py::test_schedule_over_http` can fail from Wednesday afternoon to Thursday
   morning, New York time: it looks four days ahead for a Monday. That isn't from this work.

Then, in the main folder, one after the other with no job running:

4. **OK** Merge into `main` and push. If `git status` shows local changes (a script edited in the console), stop and ask.
5. **OK** `python -m vol_fitter.db.init_db` adds `closes`. It should report no other change.
6. `python frontend/toolchain.py build`
7. **OK** `python scripts/publish_excel_contract.py`: the views read a coupled fund's own forward.
8. **OK** Restart the console.

In the console, the user:

9. Underlyings: set GPIQ's *Coupled to* to QQQ. Dividends: contribute QQQ and GPIQ if either has none.
10. Coupled: enter GPIQ's calls and `book_date`, *Get closes*, *Preview*. Check the closes, the misses and the forward
    against the contributed one, then *Run*.

To go back: revert the merge, rebuild, restart. `closes` can stay, nothing else reads it.

## Adding a fund

Register it and its parent in Underlyings, couple them, contribute dividends and repo for both, then open it on the Coupled
tab: it starts from a template script.

## Later

- The GPIQ tab stays until the clean-up pass.
- Runs are started by hand; no schedule yet.
