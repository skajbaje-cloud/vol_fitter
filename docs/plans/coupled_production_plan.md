# Coupled names in production: 10–20 ETFs

Status: **proposal, nothing built.** Follows `gpiq_surface_plan.md`. Decisions still open are at the end.

## What has to change

| Today | Problem with 10–20 funds |
|---|---|
| One Python script per fund holds the book, the rule and the fee | The book changes weekly, the rule hardly ever; 15 near-copies to edit |
| Strikes in `portfolio()` are fractions of the parent's spot at the snapshot | They move with every run, so they must be re-entered each time |
| The run starts at a snapshot's spot; on div repo the fund's spot comes from a different snapshot than the parent's | Fund and parent are not taken at the same moment |
| "Today" is the date of `snapshot_ts`, which is the PC's clock | A PC in Asia is a day ahead of New York (see *Checks*) |
| Calls sold since the book was typed are missing; an expired call stops the run | Every fund breaks or goes stale weekly |
| The Coupled tab shows one fund at a time | No overview, no batch run |

## Proposal

### 1. Split the script into a book and a rule

- **Book** (changes often): expiry, **fixed strike**, size as % of the holding, dated. Every save is a new version.
  Sizes stay in %: contracts × spot over holding × spot does not move with spot.
- **Rule** (changes rarely): sell x% of the holding, every week or month, expiring in n weeks, struck at y% of spot
  that day, plus the fee. Stays in percentages, as now.
- **One shared covered-call strategy** reads the rule from the database. A fund that does not fit keeps its own script,
  which then holds only `trade_dates()` and `trade()`.

### 2. Fixed strikes

`Call.strike` becomes a level. Each fund has an optional *strikes quoted on* RIC (GPIQ sells QQQ calls, its parent is
NDX). Strikes are stored as quoted and converted at run time with two closes of the same session:
`K_parent = K × close(parent) / close(quoted on)`. Blank means the strikes are already on the parent.

### 3. Start from the last common close

- **Close date D** = the newest finished session with an official close for the fund, its parent and the *quoted on*
  RIC. Exchange calendar dates, never the PC's clock. A fund behind the latest session runs on its own D and says so.
- **Closes** come from LSEG daily history in one request for all names, and are stored, so a run can be repeated
  without Workspace.
- **Parent smile:** the newest parent fit from session D or before. Its parameters are in delta, so they are kept as they
  are and only the spot moves to the close. Forwards are rebuilt at the close (div repo: exactly; implied: scaled by
  close / snapshot spot). Business time counts from D.
- The table shows the parent fit's age and its spot gap to the close; amber when older than D or the gap is over 1%.
  A parent snap at 15:50 New York keeps both small.

### 4. Bring the book up to D automatically

Expired calls drop out. For each trade date after the book's date and up to D, the rule is replayed on that day's
actual close, which gives the missing sale and its fixed strike. These rows are marked *filled by the rule* until a new
book is pasted. This reuses the engine's existing one-path dry run, on real closes instead of the forward.

### 5. Every coupled fund on its div repo forward

These funds pay large distributions (GPIQ: 0.45 a month on about 52.50, roughly 10% a year), so a run without them has
the wrong forward. Production needs each fund's currency and dividend list; repo defaults to zero. This drops the
"implied" mode for coupled names. The surface is stored at the fund's own snapshot of session D if it has one (so its
quotes and the curve meet in Plots), else as a "coupled" row stamped at D's close.

### 6. The Coupled tab

- **Top:** one row per fund: closes, calls live, % sold, parent fit and spot gap, ATM at the first and sixth expiry,
  difference to the parent, last run, status. Tick funds, press **Run**. A fund that cannot run says why.
- **Below, for the chosen fund:** *Book & rule* (paste rows from a spreadsheet: expiry, strike, size), *Surface* (today's
  view, unchanged), *Past runs*.
- The GPIQ tab goes: it only shows the first test run, which the Coupled tab replaced.

### 7. Running 15 funds

One after another on the existing fit queue. About 2 minutes each at 200,000 paths (113 s measured for GPIQ), so 15
funds take about half an hour. No parallel runs and no paths shared between funds: a fund's result must not depend on
which others were ticked.

## Database

Three new tables, no changes to existing ones:

| Table | Holds |
|---|---|
| `closes` | RIC, session date, close |
| `coupled_rules` | one row per fund: fee, sell %, every, weeks, strike %, quoted on, own script or shared |
| `book_calls` | expiry, strike, size per book version. Versions reuse `div_repo_versions` (new kind `book`) and its as-of logic |

## Steps

Each step ends with tests and its own commit.

0. **Probe, on the PC with Workspace** (cannot be done in the cloud): which LSEG field gives official, unadjusted daily
   closes for `.NDX`, `QQQ.O`, `GPIQ.O`, and when today's close appears. A small script, like `batch_probe.py`.
1. **Closes and the close date.** Table, fetch job, `last_common_close()`. Replaces the PC-clock date in the coupled run.
2. **Fixed strikes, book and rule.** Tables, conversion, replay, shared strategy. GPIQ moved over.
3. **Run from the close.** Parent smile and carry moved to D's close; storing as in section 5.
4. **API and the new Coupled tab**, with batch run.
5. **Clean up.** GPIQ tab, its routes and scripts, `Fund.run` / `FundRules` in `etf/nav.py`; README files.

**Accepted when:** (a) with the close equal to the snapshot spot, GPIQ with fixed strikes gives the same surface as
today's script, same seed; (b) a snapshot stamped in any PC time zone gives the same surface; (c) the forward check stays
within 0.05%; (d) a week of skipped book updates still runs, with the filled sales shown.

## Checks behind this plan (2026-12-25)

The real engine on made-up NDX smiles close to the 2026-12-19 fit, so sizes are indicative.

- **Fixed against floating strikes** (40,000 paths, same seed). Floating strikes give a first-month ATM of 17.2%
  whatever the index does. With the strikes fixed: 16.5% after a 5% rally, 18.3% after a 5% fall. By the sixth month the
  difference is 0.1.
- **PC clock.** A snapshot taken Wednesday 15:15 in New York on a PC in Hong Kong is stamped Thursday 04:15. The quotes'
  T uses the New York date, the coupled run uses the stamp, so it loses a session: ATM +0.4 vol pts at a 20-session
  expiry, +0.1 to +0.2 further out (20,000 paths). It grows close to expiry, about +7% of the vol at 8 sessions. Friday
  snapshots are not affected.
- **GPIQ today.** Its book has a call expiring Monday 2026-12-28; a run on a snapshot from that date on stops with an error. The
  2026-12-24 sale is already missing for any run dated on or after it.

## Not in this plan

Puts, same-day-expiry calls, American exercise, premium or discount to NAV, shared paths between funds, adjusting the
parent smile for the spot gap (`vol_fitter.dynamics` could do it later if the gaps turn out large).

## Open decisions

1. The list of funds, with parent and rule where known.
2. The units the strikes will be entered in (QQQ / SPY as in holdings files, or index points).
3. Fill missed sales with the rule, or stop until a new book is entered.
4. Run by button, or also automatically after the close.
5. Dividends for every fund entered by hand, or pulled from LSEG.
6. Removing the GPIQ tab and test scripts.
