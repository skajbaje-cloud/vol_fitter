# Rate curves, discounting spread and dividend schedules

**Status, 28 Dec 2026: step 1, the Rates tab, is live. Steps 2 to 6 are in main in both projects, and the live databases have their tables. They start with the next console restart.** Each step has a "Built" note saying where it differs from the plan. Step 7 is later. Step 8 waits until you ask for it: fits stay off the marked dividends and rates.

The goal is a dividend schedule and a repo spread per name that you have looked at and accepted, on a rate curve snapped from LSEG. American options can then be priced as American.

For US names this replaces the draft `dividends_tab_plan.md` (branch `claude/dividends-tab`).

## Decisions

| Topic | Decision |
|---|---|
| Names | The US names already in vol_fitter. You'll add SPX and TSLA later; nothing here depends on them. **To build later:** the other markets, greyed out on the Dividends tab until then. They need their own trading days, local time for a snap's day, a rate curve and a discounting spread per currency |
| Curve | SOFR zero curve from LSEG, one setting per currency |
| Rate snaps | 10:15 and 15:15 New York |
| Discounting | SOFR + a discounting spread you mark, one per currency for now, stored by clearing house (OCC) |
| Drift | SOFR + repo, one per underlying. Specials go down from the starting point, index collateral positive |
| Starting repo | Major US names start at the discounting spread, +43bp today |
| Screens | In the vol_fitter console |
| Dividend maths, pricing, RLHF | In carry_rlhf, behind a small local service |
| RLHF curve | Placeholder from the start, switched on later |
| Contributing | Saves to the database only |
| Switching the fits | Later. Forward and pricer change together: American pricing only where the options are American |

## Conventions and formulas

### Dates and time

```
t0         New York date of the option snap (snapshot_ts is Hong Kong time)
settle(d)  the next US settlement day after d: NYSE sessions, minus Columbus Day and Veterans Day
τ(T)       = (settle(T) − settle(t0)) / 365         used for rates, repo and dividends
```

Settlement dates matter: with plain dates, SPY and QQQ forwards jump by about $0.20 at Dec 31.

### SOFR curve from LSEG

- **RICs:** `USDSROIS{tenor}Z=R` for `ON, 1W, 1M, 2M, 3M, 6M, 9M, 1Y, 1Y3M, 1Y6M, 1Y9M, 2Y, 2Y3M, 2Y6M, 2Y9M, 3Y, 4Y, 5Y`. Checked live on 28 Dec. Other tenors, such as 2W, 4M and 18M, come back empty.
- **Live fields:** `PRIMACT_1` (zero yield, %), `MATUR_DATE`, `VALUE_DT1`, `VALUE_TS1`.
- **Daily history:** `get_history`, fields `ZERO_YLD1`, `DISC_FACT`, `START_DT`, `MATUR_DATE`. Checked for 21 to 24 Dec.
- **LSEG returns the first day of a history request only in part,** so ask from a week earlier and drop it.
- **The yields compound annually, and 29 February isn't counted.** Converted as below, they give LSEG's own discount factors to 2e-8, on 603 points from Nov and Dec.

```
x_k  = (MATUR_DATE − curve date) / 365          stored as tenor_years
n_k  = days from curve date to MATUR_DATE, less any 29 February
y_k  = ln(1 + yield/100)·(n_k/365) / x_k         stored as zero_rate, continuously compounded
y(x) = linear between points, flat beyond them

x(d) = (settle(d) − t0) / 365
z(T) = [ y(x(T))·x(T) − y(x(t0))·x(t0) ] / τ(T)
```

### Discounting and drift

```
P(T) = exp( −(z(T) + d(T))·τ(T) )       d = discounting spread
G(T) = exp(  (z(T) + s)·τ(T) )          s = repo spread over SOFR
```

### Box spread, used to mark d

For each expiry, over strikes with both call and put quoted, with |ln(K/spot)| under 0.6 for European names and 0.12 for American:

```
yᵢ  = Cᵢ − Pᵢ                                European options
yᵢ  = (Cᵢ − εᵢ_call) − (Pᵢ − εᵢ_put)         American options; ε = early exercise value from the tree
fit   yᵢ = DF·(F − Kᵢ)                       least absolute deviations, weight 1 / (½·(call width + put width))
d_j = −ln(DF)/τ(T_j) − z(T_j)
```

For American names, repeat 12 times, recalculating `ε` with the new `DF` and `F`.

### What the data shows

NDX box spread over SOFR, 9 months and longer: **+43bp**, and between 39 and 47bp on all 20 snaps from 21 to 24 Dec. Single expiries scatter from 35 to 49bp. Under 6 months they scatter from 29 to 117bp, so the front is your judgement.

Repo over SOFR fitted from options on 24 Dec, with d = 43bp and LSEG's real dividends:

| Name | Repo over SOFR | Dividend |
|---|---|---|
| AMZN | +44 to +56bp | none |
| PLTR | +30 to +43bp | none |
| NVDA | +48 to +72bp | $0.25 a quarter |
| AAPL | +21 to +30bp | $0.27 a quarter |
| SPY | +45 to +50bp | see step 4 |
| QQQ | +36 to +38bp | see step 4 |
| XLE | 0 to +38bp | last year's amounts |

**So major US names start at the discounting spread (your decision, 28 Dec).** In option prices, easy-to-borrow names sit near the discounting spread, not at 0. AMZN and PLTR pay no dividend, so it isn't a dividend error. The repo slider still shows a tick at 0. This is one day of data just before year-end, so check it again in January.

## Step 1: Rates tab

**You get:** a tab where you press Snap now, the SOFR curve is stored, and you see it. Past days can be filled in from LSEG's daily history.

**Tables** (new file `db/schema_rates.py`, same `metadata`, imported by `init_db`):

| Table | Columns |
|---|---|
| `rate_curves` | curve_id PK, currency(3), label(64), ric_pattern(64), tenors(255, comma separated), quote_field(32), history_field(32), compounding(16), timezone(64), days, enabled, is_default, created_ts; unique (currency, label) |
| `rate_curve_snaps` | snap_id PK, curve_id FK, snap_ts (same clock as `snapshots`), value_date, source (live, daily), origin (manual, schedule, backfill), status (ok, stale, failed), reason(255); unique (curve_id, snap_ts, source) |
| `rate_curve_points` | id PK, snap_id FK, tenor(8), maturity, tenor_years, quote, zero_rate; unique (snap_id, tenor) |

**Backend:**

| File | What |
|---|---|
| `rates/models.py` | `CurveDef`, `CurvePoint`, `CurveSnap` dataclasses |
| `rates/settle.py` | `SettleClock`: `ny_date(snapshot_ts)`, `settle(d)`, `tau(T, t0)`, from `exchange_calendars` XNYS |
| `rates/curve_view.py` | `CurveView(points, t0)`: `z(T)`, later `discount(T)` |
| `rates/lseg_curve.py` | `CurveSnapper.snap(def)` through `LsegClient.get_with_retry`; `CurveBackfill.run(def, start, end)` through a new `LsegClient.history` |
| `db/rate_queries.py` | `RateQueriesMixin`: save a snap, list snaps, `curve_in_force(curve_id, ts)` |
| `orchestration/rate_run.py` | `run_rate_snap(repo, curve_id, origin)`, `run_rate_backfill(...)` |
| `web/routes_rates.py`, `web/schemas_rates.py` | The endpoints below |
| `web/models.py`, `web/jobs.py`, `web/app.py`, `web/job_out.py` | New LSEG job kind `rates`, priority 0 so it runs before waiting option snaps |

| Endpoint | Does |
|---|---|
| `GET /api/rates/curves`, `POST`, `PUT /{id}` | List, add and edit curve settings |
| `POST /api/rates/curves/{id}/snap` | Queue a snap, return the job |
| `POST /api/rates/curves/{id}/backfill` `{start, end}` | Queue a daily backfill |
| `GET /api/rates/curves/{id}/snaps`, `GET /api/rates/snaps/{id}` | List snaps; one snap's points |

**Rules:**
- A snap is `ok` only if every tenor came back and `value_date` is today's New York date. Otherwise it's `stale` or `failed`, with the reason, and never used. LSEG's date rolls at midnight London, so a later date than New York's is fine.
- Daily points are stamped 17:00 New York, so an intraday option snap uses the previous day's close, never a later one.
- **Curve in force:** the newest `ok` snap at or before the option snap. Warn when it's more than one trading day old.

**Screen:** route `rates` in `App.tsx` and `types.ts`; `pages/RatesPage.tsx`, `components/RateCurveChart.tsx`, `components/CurveSettings.tsx`, `lib/rates.ts`.
```
Rates   [USD SOFR v]  [Snap now]  [Backfill from ...]      last: 28 Dec 10:15 NY · 18 points · ok
  chart: zero curve, with an earlier snap to compare
  table: tenor · maturity · LSEG yield · zero rate · change since the snap before
  settings: RIC pattern · tenors · field · compounding · time zone · default
```

**Tests:** annual to continuous conversion against a saved LSEG reply (including its `DISC_FACT`); settlement around Dec 31, Good Friday, Columbus Day; missing tenor and old value date rejected; curve in force; Hong Kong to New York date after midnight; endpoints with a fake runner.

**Done when:** a live snap is stored with all 18 points, and the 1-year swap rate it implies is within 2bp of LSEG's `USDSROIS1Y=`.

**Result, 28 Dec:** a live snap stored all 18 points in 7 seconds. Swap rates implied by it matched LSEG's quotes within 0.11bp at 6 months and 1, 2, 3 and 5 years. The backfill from 29 Oct stored 40 days with none missing. All 245 tests pass.

**Needs your OK to go live:** commit and merge, three new tables on the live database, a restart. Then add USD SOFR on the tab (the settings are filled in) and fill in daily closes from 6 Nov; your first option snaps are from 8 Nov.

## Step 2: scheduled rate snaps

**You get:** a "USD SOFR" row at the top of the Underlyings schedule, at 10:15 and 15:15 New York.

**Tables:** `rate_curve_slots` (curve_id FK, local_time; unique together) and `rate_curve_runs` (as `schedule_runs`, but with curve_id; unique (curve_id, scheduled_for_utc)).

**Backend:** `scheduling/rate_firing.py` (`RateFirer`: due, missed, reconcile), reusing `clock.firings_between`. `Scheduler.tick` and `record_missed` call it **before** the names. `GET/PUT /api/rates/schedule`. Curve firings also appear in `/api/scheduler/status`.

**Order matters:** both times are already option snap times (09:45, 10:15, 12:15, 14:15, 15:15), and all snaps share one queue. The curve goes first, so the 10:15 and 15:15 option snaps use the curve just taken. 09:45 uses the previous day's 15:15 curve; 12:15 and 14:15 use 10:15's.

**Screen:** `components/RateScheduleRow.tsx` (UnderlyingsPage is already 289 lines).

**Tests:** the curve is queued before names at the same minute; it fires once across restarts; downtime is recorded as missed; pause stops both; clock changes.

**Done when:** one full trading day shows both curve runs `done`, each before that slot's first option snap.

**Built, 28 Dec:** a scheduled snap fired on the test database and was stored before the names due at the same minute. The full trading day can only be checked once this is live.

**Needs your OK:** two new tables, a restart.

## Step 3: discounting spread

**You get:** a panel on the Rates tab with NDX's box spread by expiry, and your mark on top.

**Tables:** `discount_spread_marks` (mark_id PK, currency(3), clearing_house(8), applies_from, entered_ts, note) and `discount_spread_points` (mark_id FK, tenor_years, spread; unique together). Marks are never edited; the newest `applies_from` at or before the snap is in force.

**Backend:** `rates/box.py` (`BoxSpread.by_expiry(quotes, curve_view)`, reusing `robust_regression.lad_line_fit`); `CurveView.discount(T)`; `GET /api/rates/box?name=&snapshot_ts=`; `GET/POST /api/rates/discount-spread/{currency}`.

**Screen:** `components/DiscountSpreadPanel.tsx`
```
Discounting spread   USD · OCC   [Save mark]   in force: 28 Dec · +43bp
  chart: box spread by expiry for the ticked names, the last 5 days' NDX points in grey, your mark
  table: tenor · spread (one row = flat)      suggested: middle of NDX at 9 months and longer
```

- European names only at first, so NDX. American names join in step 4, once early exercise can be removed. They are a cross-check: on 24 Dec NVDA's box rate ran from 3.7 to 5.5% and AAPL's from 3.4 to 5.6%, too noisy to mark from.
- The panel lists every registered name with quotes, so SPX and TSLA appear when you add them.
- The suggestion is never used on its own. No mark means no discounting curve, and the screen says so.

**Tests:** a known spread recovered from made-up European quotes; a mark applies from its time and not before; changing the mark moves no saved forward.

**Done when:** the panel shows 39 to 47bp for the 21 to 24 Dec NDX snaps, and you've saved a USD mark.

**Built, 28 Dec:** NDX's 20 snaps of 21 to 24 Dec give 39.7 to 48.6bp on the curve in force at each snap, a little wider than the 39 to 47bp above. The USD mark is yours to make on the live console.

**Needs your OK:** two new tables, a restart.

## Step 4: curves 1 and 2, in carry_rlhf

**You get:** a local service that returns the LSEG schedule and the first guess for a name and snap.

### Curve 1: LSEG schedule

1. **Announced:** an event after t0 with an amount. Locked.
2. **Scheduled:** an event after t0 without an amount. The amount is the one from 52 weeks earlier. An "Extra" with no amount (SPY's and XLE's Dec 31) is dropped.
3. **Projected,** out to the last listed expiry: each regular dividend of the last 12 months, plus 364 days for each year ahead. If that isn't a trading day, use the one before. Skip it if LSEG already has a dividend within 21 days. If the last four ex-dates fall on the same day of the month (JPM's 6th), keep that day instead.
4. **Projected amounts, ETFs:** the amount from the same season last year.
5. **Projected amounts, US stocks:** the latest regular amount, times (FY3 consensus / FY2 consensus) for each full year ahead; no growth without consensus.

**Why 364 days:** it gives all four QQQ dates LSEG has scheduled for 2027. LSEG lists no future dates for SPY, and rolling by whole years would put its March dividend on Mon 22 Mar, after the 19 Mar expiry. 364 days gives Fri 19 Mar, SPY's usual third Friday.

**Why the latest amount for stocks:** NVDA went from $0.01 to $0.25 in June 2026. Splitting consensus in last year's proportions would give about $0.015 for next March.

### Curve 2: first guess from forwards

`D⁰ᵢ`, `tᵢ` are curve 1's amounts and ex-dates. Use expiries with at least 4 call/put pairs, and the 10 pairs nearest the money.

```
1.  Fᵢⱼ = Kᵢ + [(Cᵢ − εᵢ_call) − (Pᵢ − εᵢ_put)] / P(Tⱼ)
    hᵢⱼ = ½·(call bid/ask width + put bid/ask width) / P(Tⱼ)
    Fⱼ  = median of Fᵢⱼ, weighted by 1/hᵢⱼ
    eⱼ  = half the width of the range common to all Fᵢⱼ ± hᵢⱼ, or the smallest hᵢⱼ if none;
          never less than 1bp of spot

2.  F_model(T) = G(T)·[ L − Σ_{tᵢ ≤ T} m_g(i)·D⁰ᵢ/G(tᵢ) ]

3.  minimise over L, s, ln m_g:
        Σⱼ ((F_model(Tⱼ) − Fⱼ)/eⱼ)²  +  Σ_g (ln m_g / 0.15)²  +  ((s − s₀) / 0.01)²

4.  Dᵢ = m_g(i)·D⁰ᵢ
```

- `L` is the starting level, solved from the forwards; the stored spot is never used. `m_g` is one multiplier per gap between expiries.
- Announced dividends and any before the first expiry keep `m = 1`. Ex-dates don't move.
- Repo is pulled towards `s₀`, the discounting spread at 1 year (+43bp today). The pull is weak (±100bp): moving `s₀` to 0 changes fitted dividends by a cent at most.
- Start at `L = F₁`, `s = s₀`, `m = 1`, `ε = 0`. Repeat 1 to 4 three times, recalculating `ε`. `scipy.least_squares` with x_scale 1 for L, 0.001 for s, 0.1 for ln m.
- `ε` = American minus European price on the 201-step tree, at the out-of-the-money side's vol, with `div_pv = Dᵢ/G(tᵢ)` and spot = `L`. The tree runs on calendar time `Tc = days/365`, so its rates are `r = (z+d)·τ/Tc` and `b = (z+s)·τ/Tc`.
- **Shown beside it,** what forwards say was paid in each gap: `PVⱼ = Fⱼ₋₁/G(Tⱼ₋₁) − Fⱼ/G(Tⱼ)`, error `√((eⱼ₋₁/G(Tⱼ₋₁))² + (eⱼ/G(Tⱼ))²)`.

**Expected on 24 Dec,** with d = 43bp, to check the build against:

| Name, time | March dividend: last year → guess | Gap says | Repo | Worst miss, in errors |
|---|---|---|---|---|
| SPY 11:03 | 1.797 → 1.911 | 2.04 ± 0.19 | +45bp | 1.3 |
| SPY 12:19 | 1.797 → 2.000 | 2.07 ± 0.15 | +50bp | 1.3 |
| QQQ 10:50 | 0.733 → 0.711 | 0.63 ± 0.41 | +36bp | 0.7 |
| QQQ 12:19 | 0.733 → 0.710 | 0.67 ± 0.30 | +38bp | 0.7 |

These used LSEG's daily curve for 24 Dec, with nine tenors from 1 month to 5 years. The guess leans towards the schedule by design, so treat it as a start for the sliders.

**Files** (carry_rlhf, new branch from `synthetic-training`):

| File | What |
|---|---|
| `data/source_tables.py` | Add the rate, spread and `currency`, `exercise_style` columns it may read |
| `carry/market.py` | `MarketView`: z, d, P, G from vol_fitter's tables; same settlement rules and test dates as step 1 |
| `dividends/schedule.py` | `ScheduleBuilder` (curve 1) |
| `dividends/store.py` | Save fetches to the existing, empty `div_event_versions`, `div_events`, `dps_*` tables |
| `carry/implied_forward.py` | `ImpliedForward`: F, h, e, ε |
| `carry/first_guess.py` | `FirstGuess` (curve 2) |
| `carry/box.py` | Box spread for American names |
| `service/app.py`, `service/schemas.py` | FastAPI on 127.0.0.1:8010 |

Build `OptionBatch` directly from these rates. Leave `CarryCalculator` alone, because the trained networks depend on it.

| Service endpoint | Returns |
|---|---|
| `GET /health` | ok |
| `POST /dividends/fetch` `{names}` | Fetch from LSEG and save |
| `GET /schedule/{name}?snapshot_ts=` | Curve 1, each dividend with its source |
| `POST /first-guess` `{name, snapshot_ts}` | Curve 2: L, s, dividends, forwards ± error, gap amounts |
| `GET /rlhf/{name}` | `{status: "not_ready", reason}` |
| `GET /box/{name}?snapshot_ts=` | Box spreads for an American name |

**In vol_fitter:** `names.exercise_style` ("A" or "E"), filled from LSEG search (`filter="RIC eq '<one option>'"`, `select="RIC,ExerciseStyle"`; checked: SPY and AAPL "A", NDX "E").

**Tests:** curve 1 on saved SPY, QQQ, NVDA, JPM, XLE and AAPL replies; curve 2 exact on noise-free prices with both pulls off; no dividend in a gap; announced ones unmoved; the table above within 2 cents and 3bp.

**Done when:** you've reviewed SPY, QQQ, XLE, AAPL, NVDA and JPM.

**Built, 28 Dec:** SPY and QQQ match the table above within 2 cents and 3bp. What differs from the plan:

- The guess repeats until it settles instead of three times. SPY needs about 10 passes.
- Trading days come from a rule in the code, so `exchange_calendars` isn't needed. An ex-date that would land on a Monday holiday goes to the Tuesday; other closed days go to the day before. This matches LSEG's June dates for 2022 to 2026.
- `names.exercise_style` is filled at a name's first snap. Until then the service goes by the RIC, and the screen says so.
- Box spreads from American names carry a few bp of tree error, so they are a cross-check only.
- The service was tested on copies of the data. Its login can't see the test database.

**Needs your OK:** `exercise_style` column; `currency = USD` on the US names that have none (fits don't use it while they're on the implied forward); installing `exchange_calendars` in the carry_rlhf environment.

## Step 5: slider screen

**You get:** the Dividends tab, with the RLHF placeholder.

```
Dividends  [SPY.N v] [24 Dec 12:19 NY v]  SOFR 23 Dec close · d +43bp   [Get LSEG dividends] [Start from 1 | 2 | 3]
  expiry strip: one box per expiry, coloured by the gap between call and put vols
  chart: strike against vol for that expiry: call bid, call ask, put bid, put ask
  table: ex-date | 1 LSEG | 2 forwards | 3 RLHF (not ready) | yours | [amount] [date] | lock
  repo:  slider starting at the discounting spread, with a tick at 0
  table: expiry | implied forward ± error | model forward | miss
```

- **What to look for:** call and put bid/ask ranges should overlap. Calls above puts at an expiry mean the forward there is too low.
- **Vols are American, on the unadjusted model forward.** Adjusting it would hide the misfit you're looking for.
- **`L` stays at curve 2's value while you drag,** so a dividend only moves the expiries after it.
- **Date slider** moves by trading day with expiries marked. A move that doesn't cross an expiry barely shows, and the screen says so.
- **Curve 3** is a greyed column, button and legend entry with the reason. It returns the same shape as 1 and 2 (dividends + repo), so switching it on changes no screen or table.
- **Vol time:** shown as `σ·√(Tc/T)`, with T the stored business time, so vols compare with the Plots tab.
- **Speed:** while dragging, the 20 pairs nearest the money of the chosen expiry; on release, the full chain. 400 vols took 0.15 s at 101 steps.

**Build:** service endpoint `POST /vols` `{name, snapshot_ts, L, s, divs, expiry, scope}`. In vol_fitter, `web/routes_carry.py` passes calls to the service with `httpx` (`CARRY_SERVICE_URL`, 10 s timeout, a clear message when it's down), so the browser still uses one port. Frontend: route `dividends`; `pages/DividendsPage.tsx`, `components/DividendTable.tsx`, `components/CallPutVolChart.tsx`, `components/ExpiryStrip.tsx`, `lib/carry.ts`.

**Tests:** vols from prices made with known dividends come back within 0.02 vol points of an 801-step tree; the placeholder can't be selected; the tab explains itself when the service is down and the other tabs still work.

**Done when:** dragging feels immediate on SPY and NVDA, and you're happy with the picture.

**Built, 28 Dec:** dragging on SPY redraws in about 40 ms, and the full chain follows in 0.2 to 0.4 s after you stop. What differs from the plan:

- 101 tree steps while dragging and 201 for the full chain. Vols hold to 0.02 points of an 801-step tree (0.03 while dragging) up to half a standard deviation in the money. Deeper in, where a price is nearly all intrinsic, prices hold to about a cent on a $100 stock.
- The chart opens near the money, with a switch to all strikes.
- You can add a dividend LSEG doesn't list, and set one to 0 to strike it out.

**Needs your OK:** a restart, and starting the carry service.

## Step 6: contribute

**Tables** (vol_fitter, `db/schema_carry.py`):

| Table | Columns |
|---|---|
| `carry_marks` | mark_id PK, name_id FK, snapshot_ts, curve_snap_id FK, discount_mark_id FK, level, repo, started_from (lseg, forwards, rlhf), entered_ts, note |
| `carry_mark_divs` | id PK, mark_id FK, ex_date, amount, kind (announced, scheduled, projected, manual), lseg_ex_date, lseg_amount, edited |

- `POST /api/carry/{name}/marks` saves dividends and repo together. Marks are never edited or overwritten.
- **In force:** the newest mark made on a snap at or before the one being priced. `L` is solved again on the new snap; only dividends and repo carry over.
- **For training:** the service also saves curves 1, 2 and yours in carry_rlhf's `carries` and `carry_divs`. `CARRY_ORIGINS` needs `first_guess` and `human`, so that check constraint is replaced (the table is empty).

**Why not the existing Div repo tables?** GPIQ.O already fits on them, so writing there would change its fits. They stay as they are until step 8.

**Tests:** save, reload and rebuild give the same forwards; GPIQ's forwards and fits are identical before and after.

**Done when:** you've contributed one name and reloaded it.

**Built, 28 Dec:** on the test database, AAPL was contributed with an amount changed, a date moved, one dividend struck out, one added and the repo moved. It came back with the same rows and forwards, and carried over to a snap three days later. GPIQ's forwards and fits are identical on main and on this branch. Details the plan left open:

- Opening a contribution on a later snap keeps its amounts, and its dates where you moved them. LSEG wins where it has since announced a dividend, and for dates beyond the contribution.
- `L` is also solved again if the snap's curve or discounting spread has changed.
- `started_from` can also be `mark`, for one that began from an earlier contribution. In `carry_rlhf`, `carry_divs` also needed the kind `manual`; `init_db` widens both constraints.
- If the service is down when you contribute, the contribution is saved and the screen says its training copy wasn't.

**Needs your OK:** two new tables, the constraint change in `carry_rlhf`, a restart.

## Later

**Step 7: RLHF curve on.** Needs a feature builder for real snaps, retraining with SOFR up to about 5% (it has seen 3.5 to 3.85%) and settlement dates, and your contributions as feedback. It goes live when it beats curve 2 on real snaps it hasn't seen. It can't move ex-dates.

**Step 8: switch the fits, name by name.** `names.forward_source` gets a new value, `marked`, which changes the forward and the pricer together:

| | European options | American options |
|---|---|---|
| Forward | Marked dividends and repo, adjusted to the implied forward | The same |
| Discounting | SOFR + discounting spread | The same |
| Vols and Greeks | Black-76, as today | American tree with the marked dividends |
| Implied forward | Call minus put, as today | Call minus put with early exercise removed |

```
adjusted repo at expiry j:   sⱼ = s + ln(Fⱼ / F_model(Tⱼ)) / τ(Tⱼ)
```

- `names.exercise_style` picks the pricer. The smile fit doesn't change and surfaces aren't labelled American or European.
- The tree needs only numpy, so the fitter can use it directly.
- Names you haven't switched keep today's fits exactly.
- The old div repo forward gets fixed then too: it dates New York afternoon snaps a day late and starts from the stored spot.

**Built for American names, 29 Dec, for QQQ first:** on QQQ's 28 Dec 23:18 snap, call and put bid-ask vols overlap at every strike of all 14 expiries. December 2027 has 78% of its quotes inside bid-ask, against 16% on the European vols. What differs from the plan:

- The switch is `names.force_european`, on by default, not a new `forward_source`. Off, `exercise_style` picks the pricer, and European options keep today's fits.
- Each fit row records `forward_source = "american"` with the forward and discount factor it was made on (`fit_forward`, `fit_discount_factor`). `forward` and `discount_factor` stay the snapshot's put-call parity ones.
- Only early exercise comes from the tree (101 steps); the rest of each price is Black-76. Prices are within 7 cents of carry_rlhf's 2001 steps, which is 0.03 vol points at most.
- The starting level is solved on each snap from its forwards, so a late spot doesn't matter.
- A missing curve, spread, contribution or exercise style stops the fit with a message. Snapshots from before the first contribution are left as they are.
- Not solved by this: expiries up to September 2027 still fail. Their vols are consistent, since the Lab's curvature study passes inside bid-ask, but quotes about 0.1 vol points wide are tighter than the four-parameter smile can follow.

## Building rules

- One branch per step from main, in its own worktree. vol_fitter runs against `vol_fitter_dev` with `VOL_FITTER_SCHEDULER=off`, on a free port (8006 onward).
- `vol_fitter_dev` has only one NDX snap. Copy the 21 to 24 Dec snaps of NDX, SPY, QQQ, AMZN, AAPL and NVDA into it before step 3. The live database is only read.
- Tests use the disposable `vol_fitter_test` database, as today. The existing suites must stay green in both projects.
- Files under 200 lines, dataclasses in `models.py`, a logger in every module.
- carry_rlhf reads vol_fitter's database and never writes to it. Credentials stay in `.env`.
- Don't fetch dividends during option snaps. Two programs can hold LSEG sessions at once, but this hasn't been tried under load.
- Every live database change, restart, commit, merge and push waits for your OK.

## Known limits

- **Stored spot looks delayed** on `.O`, `.N` and index names. Nothing here uses it for forwards.
- **A dividend before the first expiry can't be seen** in forwards, so it comes from curve 1.
- **Monthly expiries** (QQQ, SPY) place a dividend within a month at best.
- **The scheduler ignores holidays and early closes.** On a holiday the curve snap is marked `stale` and not used.
