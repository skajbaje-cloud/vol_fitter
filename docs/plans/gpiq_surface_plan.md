# GPIQ vol surface from simulated NDX paths

## Context

The coupling (`docs/plans/covered_call_coupling_plan.md`, run A, merged in `b5c725c`) gives a joint law of NDX
across expiries that matches today's monthly smiles to about 1 vol pt RMS. This phase turns NDX paths into GPIQ
paths by running the fund's rules over them, then reads GPIQ's vol surface off those paths.

1. **NDX paths:** the coupling on the fund's event grid (weekly), not just the monthlies.
2. **GPIQ paths = f(NDX path):** a NAV recursion with GPIQ's call ladder, distributions and fee.
3. **GPIQ surface:** European options on GPIQ priced off the paths at each GPIQ expiry, then fitted with vol_fitter's smile.

**Not this phase:** American exercise of the listed GPIQ options (treated as European, as everywhere in
vol_fitter), GPIQ's premium/discount to NAV, other ETFs, and a daily production run.

## What GPIQ does (researched 2026-12-20)

| Item | Finding | Source |
|---|---|---|
| Equity sleeve | Holds the Nasdaq-100 stocks directly, ≈ 100 % of net assets (stocks $6.247 bn vs net assets $6.242 bn on 2026-09-30) | N-PORT 2026-09-30 |
| What it writes | **OTC calls on QQQ** (counterparties Morgan Stanley, Citadel, RBC); never on single stocks | N-PORT, every quarter-end since 2025-09 |
| Ladder | **Weekly tranches, about four live**, expiring on consecutive Fridays up to ~1 month out. A tranche is rolled 1–3 trading days before its expiry into a new one about 4 weeks out | N-PORT, five quarter-ends (table below) |
| Strike | Near the money at sale: strike ÷ QQQ close 4–5 weeks before expiry is mostly 99–101 % (range about 97–102 %); non-round strikes (e.g. 746.53) mean they are set as a % of a reference price | N-PORT strikes vs QQQ closes |
| Overwrite (call notional ÷ stocks) | 36.8 % (2025-09), 37.9 % (2025-12), 27.7 % (2026-03), 23.7 % (2026-06), 36.0 % (2026-09); prospectus band 25–75 % | N-PORT; prospectus |
| Premium check | 2026-10-30 tranche: $17.58 per share on K = 746.53 ≈ 2.4 % of spot, i.e. an ATM call at ≈ 19 % vol | N-PORT schedule (premiums received) |
| Distribution | Monthly, ex-date = first business day. **Amount = 0.874 % of the prior close**, every month for 17 months (0.868–0.878 %), i.e. 10.5 %/yr of NAV | Yahoo / stockanalysis dividend history |
| Fee | 0.29 %/yr | prospectus |
| QQQ vs NDX | QQQ = 0.02433 × NDX, stable to ±0.2 % over 2025-07 → 2026-12 | Yahoo closes |
| Today | GPIQ 52.50, QQQ 677.90, NDX 27 826.76 (2026-12-18 close); AUM ≈ $6.9 bn | Yahoo, stockanalysis |
| Tracking | GPIQ total return +22.4 % vs NDX price return +21.6 %, 2025-07-15 → 2026-12-18 | Yahoo |

Quarter-end ladders (expiry, QQQ strike, contracts of 100 shares):

| Quarter-end | Tranches |
|---|---|
| 2025-09-30 | 10-03 572 (2 891) · 10-10 576 (2 130) · 10-17 589 (2 499) · 10-24 600 (2 690) · 10-31 596 (871, roll in progress) |
| 2025-12-31 | 01-09 627 (3 290) · 01-16 617.5/619.5 (3 699) · 01-23 619.5/626 (4 484) · 01-30 626 (4 269) |
| 2026-03-31 | 04-02 604.71 (3 665) · 04-10 596.20 (3 162) · 04-17 587 (3 839) · 04-24 565.89 (4 027) |
| 2026-06-30 | 07-10 717.60 (3 289) · 07-17 724.97 (3 467) · 07-24 741.88 (4 677) · 07-31 713.42 (5 264) |
| 2026-09-30 | 10-09 719.04 (5 464) · 10-16 718.26/719.34 (8 179) · 10-23 719.34/746.53 (9 295) · 10-30 746.53 (7 887) |

**Today's tranches are not public.** The next N-PORT (2026-12-31) is filed around late February 2027. Goldman's daily
holdings are on the fund page behind an investor-type gate. Inferred from the rule (strike ≈ QQQ close at sale):

| Expiry | Sold about | Strike (QQQ) | Strike (NDX) | Moneyness today |
|---|---|---|---|---|
| 2026-12-24 | 2026-11-19 | ≈ 645 | ≈ 26 510 | 5 % ITM |
| 2026-12-31 | 2026-11-25 | ≈ 634 | ≈ 26 060 | 7 % ITM |
| 2027-01-08 | 2026-12-04 | ≈ 654 | ≈ 26 900 | 4 % ITM |
| 2027-01-15 | 2026-12-11 | ≈ 641 | ≈ 26 330 | 6 % ITM |
| 2027-01-22 | 2026-12-18 | ≈ 678 | ≈ 27 860 | ATM |

Because most live calls are in the money, the real strikes matter for the first month of the GPIQ surface.

## Data vol_fitter has

- `.NDX` only: 110 snapshots since 2026-11-08, **monthly expiries only** (`names.expiry_filter = "monthly"`).
  No NDX weeklies, no QQQ, no GPIQ options.
- Rates: `maturity_params.discount_factor` per NDX expiry. NDX dividends come through the forwards.

## Design

### Step 1: NDX paths on the fund's grid

- **Grid:** every Friday (Thursday when Friday is a holiday) from today to the last GPIQ expiry (default 2027-06-17,
  the coupling's horizon), about 26 steps. All GPIQ listed expiries (monthly third Fridays) and the 1st-business-day
  distribution dates must be grid points; distribution dates are added as extra nodes.
- **Weekly marginals:** interpolated from the monthly fits. Default: total ATM variance linear in business-time T, the
  other smile parameters linear in T, with a calendar check (call prices non-decreasing in T at fixed log-moneyness).
  Snapping NDX weeklies instead needs a DB change (`expiry_filter = "all"` on `.NDX`; see *Decisions*).
- **Coupling:** run A unchanged, on the weekly grid. The coupling already takes any step length. λ is per step, so keep
  the monthly decay: λ_week = 0.35^(Δt_week / Δt_month) ≈ 0.78. sd_ref and the clip follow from the step lengths as now.
  Check that the monthly marginals are still matched as well as the monthly-step run (vol RMS by monthly expiry).
- **Output per path and node:** S_t, the memory state h_t, and the step laws (for conditional pricing).

### Step 2: GPIQ NAV recursion over each path

Work in NDX units. The fund holds u_t units of the NDX basket with dividends reinvested, so the sleeve is worth u_t S_t.
All cash flows buy or sell basket units (no cash account), so NAV_t = u_t S_t − (value of the live short calls).

At every node, in this order:

1. **Accrual since the last node:** u ← u · exp((q − fee) Δt), with q the NDX dividend yield implied by the forward
   and discount factor, and fee 0.29 %.
2. **Expiring tranche:** pay n_i (S_t − K_i)^+ by selling basket units.
3. **New tranche** (each Friday): notional n = (ω / 4) · NAV_t / S_t units, strike K = m · S_t (m = 1.00 by default),
   expiry 4 weeks later; premium n · C_t received by buying basket units.
4. **Distribution** (first business day of the month): NAV ← NAV · (1 − 0.00874), paid by selling basket units.
5. **Start:** NAV_0 = GPIQ close × shares; today's live tranches from the holdings file (or the inferred ladder above),
   with ω_0 taken from them.

GPIQ price = NAV per share (no premium or discount).

**Conditional call values C_t** (premium at sale, and the mark-to-market of live tranches at a GPIQ expiry) must come
from the same model. Under the coupling, future returns depend on the path only through h_t, so:

- **Premium of a new tranche** (struck at m · S_t, 4 weeks): its value / S_t is a function g_j(h_t) of one variable per
  roll date. Compute it on a grid of about 41 h values by nested simulation (common inner draws, 4 weekly steps),
  then interpolate.
- **Live tranche with r weeks left:** value / S_t = G_{j,r}(h_t, ln(S_t/K)). For r = 1 it is one coupling step, so
  `coupling.conditional.conditional_call` is exact. For r = 2–3, a 2-D grid by nested simulation.
- **Cross-check:** regression of the realised discounted payoff on (h_t, ln S_t/K) across outer paths
  (Longstaff–Schwartz style). Grid and regression should agree to MC error.

### Step 3: GPIQ surface

For each GPIQ expiry T on the grid:

1. NAV_T on every path, including minus the value of live tranches (step 2).
2. **Forward check:** the overlay is self-financing at model prices, so E[NAV_T] = NAV_0 · e^{(r − fee) T} ·
   (1 − 0.00874)^{n(T)}, with n(T) the number of distributions. A failure means the premiums or marks are not
   model-consistent. This is the main correctness test of steps 1–2.
3. European calls and puts on GPIQ_T over a delta-space grid; invert to implied vols against the paths' own forward
   (as in the coupling).
4. Fit with vol_fitter's smile (σ_atm, skew, κ_put, κ_call; smile_w 0.7), so GPIQ comes out in the same parameters
   as every other name. Write a GPIQ `maturity_params`-shaped table to `out/` (no DB writes).
5. Plots: GPIQ smile per expiry against NDX's smile at the same expiry; ATM term structure; the GPIQ forward and
   distribution schedule; how the surface moves with ω (25 / 35 / 50 / 75 %) and with λ (0 / 0.35 / 1).

## Validation

1. **Historical replay of f(NDX)** (before any MC): run the step-2 recursion on realised daily NDX/QQQ closes,
   2025-07 → 2026-12, with the ladder rule. Use ω from the N-PORT quarter-ends (interpolated) and premiums from a vol
   proxy (VXN, from Yahoo) or from the N-PORT premiums where known. Compare with actual GPIQ total return (+22.4 %),
   daily tracking error, and the daily beta of GPIQ to NDX. This tests the fund rules, independent of the coupling.
2. **Forward check** (step 3.2) at every GPIQ expiry.
3. **Monthly marginals** still matched after moving the coupling to a weekly grid.
4. **Listed GPIQ options**, if snapped (decision 4): model surface against market by expiry and delta.
5. **Sanity checks:** GPIQ ATM vol below NDX's, roughly scaled by (1 − ω · call delta); GPIQ upside capped, so call
   wings cheaper and skew steeper than NDX's at short expiries.

## Package layout (new: `src/vol_fitter/etf/`)

| Module | Contents |
|---|---|
| `fund_rules.py` | `FundRules` dataclass (ω, tranches, tenor, strike moneyness, distribution rate and calendar, fee, QQQ/NDX ratio); GPIQ defaults from the table above |
| `holdings.py` | Live tranches: load from a holdings file or infer from the rule and price history |
| `grid.py` | Fund event grid (Fridays, distribution dates, GPIQ expiries) and weekly NDX marginals interpolated from the monthly fits |
| `conditional_values.py` | Nested-simulation grids g_j(h) and G_{j,r}(h, ln S/K); regression cross-check |
| `nav.py` | Vectorised NAV recursion over paths (step 2) |
| `surface.py` | GPIQ option prices, implied vols and smile fit per expiry (step 3) |
| `replay.py` | Historical replay on realised closes (validation 1) |
| `scripts/gpiq_study.py` | CLI: snapshot, ω, λ, strike rule and holdings source in; tables, plots and an HTML report out |

Tests (synthetic): the NAV recursion with ω = 0 equals the total-return basket less fee and distributions; with
deterministic paths it equals hand-computed cash flows; the forward identity holds under a known Black-Scholes coupling;
interpolated weekly marginals reproduce the monthly ones at monthly nodes.

## Decisions needed

1. **Today's tranches.** (a) You download the daily holdings file from Goldman's GPIQ page (it asks for an investor
   type); (b) you let me pass that gate in the browser; or (c) start with the inferred ladder above and replace it later.
2. **Weekly NDX marginals.** Interpolate from the monthly fits (default, no DB change), or switch `.NDX` to
   `expiry_filter = "all"` so weeklies are snapped and fitted (a DB change; more quotes per snapshot).
3. **Overwrite ω.** Fixed at 35 % (default, close to the last two quarter-ends), with 25 / 50 / 75 % as sensitivities;
   or a rule tied to vol level. Five quarter-ends are too few to estimate such a rule.
4. **Listed GPIQ options for validation.** Add GPIQ as a vol_fitter name (LSEG chain; a DB write), or a one-off
   snapshot, or skip. Open interest is thin (about 12.8 k contracts on 2026-12-11).
5. **Strike rule.** ATM at sale (default), with 98 % and 102 % as sensitivities.

## Sources

- N-PORT filings, Goldman Sachs ETF Trust (CIK 1479026), series "Goldman Sachs Nasdaq-100 Premium Income ETF":
  accessions 0000940400-25-011090 (2025-09-30), -26-007134 (2025-12-31), -26-022138 (2026-03-31),
  -26-034789 (2026-06-30), -26-046972 (2026-09-30); `primary_doc.xml` and the schedule `752133GS093026.htm`.
- Goldman fund page: am.gs.com/en-us/advisors/funds/detail/PV105259/38149W630/goldman-sachs-nasdaq-100-premium-income-etf
- Distribution history: stockanalysis.com/etf/gpiq/dividend/; prices and distributions: Yahoo Finance chart API (QQQ, ^NDX, GPIQ).

## Test run (2026-12-20)

Run: `python scripts/gpiq_test_run.py` then `python scripts/gpiq_plot.py out/gpiq/NDX_20261219_041511_test`
(200 000 paths, about 4 minutes). Stand-in inputs, to be replaced when this is productionised:

- Starting ladder (notional as % of the index holding, strike as % of today's spot): 4.61 % @ 100 % to 2027-01-22,
  5.45 % @ 95 % to 2027-01-15, 4.85 % @ 97 % to 2027-01-08, 8.20 % @ 98 % to 2026-12-28 (23.1 % overwrite). Each
  tranche rolls at its expiry into a call 28 days out, struck at 100 % of spot then, same weight.
- QQQ proxied by NDX (dividends reinvested at the yield implied by the forwards and discount factors); no GPIQ
  distributions; fee 0.29 %; European options; GPIQ expiries = the first six NDX monthlies.

**Change from the design above: no weekly coupling fit.** Fitting run A to interpolated weekly marginals node by node
failed: each step chases the chain's accumulated misfit, conditional vol jumps between 21 % and 40 % from week to
week, smile errors grow to 3–4 pts, and the one-session steps (the Monday tranche lands one session after a Friday
one) break the MGF guard (c ≈ 59, or c ≈ −269). Instead, run A is fitted to the monthlies as accepted (λ 0.35, seven
expiries to 2027-07-16) and each month is split at the grid dates into NIG pieces in proportion to business time.
NIG is infinitely divisible: a piece covering a fraction w of month k is w μ_k + √w σ_k(h) ε_w with
ε_w ~ NIG(s0/√w, κ0/w) standardised, so the pieces add up to the calibrated monthly law exactly and each is a
martingale increment. ATM variance accrues linearly in business time between monthlies, which is the
interpolation rule. Month 1 uses the NIG fitted to the first monthly, not the cut market law. The state at a grid
node is two numbers (h for the rest of the month, g = λh + the month's return so far), so the conditional call
tables are 2-D in state (21 × 25 grid, 10 000 inner paths, common draws, control variate on E e^R = 1). Code:
`src/vol_fitter/etf/` (`grid`, `paths`, `nav`, `surface`). The table matches the exact one-step `conditional_call`
to 2 % in the tests.

Results (`out/gpiq/NDX_20261219_041511_test/`):

| Expiry | GPIQ σ_atm | NDX σ_atm | GPIQ skew | NDX skew | GPIQ κ_put | GPIQ κ_call | NDX κ_call | fwd check |
|---|---|---|---|---|---|---|---|---|
| 2027-01-15 | 17.3 % | 19.6 % | 0.044 | 0.039 | 0.025 | 0.016 | 0.009 | 0.00 % |
| 2027-02-19 | 19.0 % | 21.2 % | 0.051 | 0.044 | 0.025 | 0.012 | 0.009 | −0.01 % |
| 2027-03-19 | 19.7 % | 21.9 % | 0.053 | 0.046 | 0.031 | 0.008 | 0.010 | −0.03 % |
| 2027-04-16 | 20.1 % | 22.3 % | 0.054 | 0.046 | 0.033 | 0.007 | 0.008 | −0.03 % |
| 2027-05-21 | 20.3 % | 22.6 % | 0.055 | 0.046 | 0.035 | 0.006 | 0.008 | −0.03 % |
| 2027-06-17 | 20.6 % | 22.7 % | 0.054 | 0.048 | 0.035 | 0.005 | 0.012 | 0.00 % |

- GPIQ ATM vol is 2.1–2.3 pts under NDX at every expiry; the skew is steeper, and the call wing much lower (the
  overwrite caps the upside). Deep puts converge towards NDX.
- The forward check (E[NAV_T] against NAV_0 e^{−fee T} / DF_T) holds to 0.03 %, so premiums and marks are
  model-consistent. vol_fitter's smile fits the simulated GPIQ vols to 0.03–0.11 pts RMS.
- New 4-week ATM premiums: 2.3–2.7 % of spot (the 2026-10-30 tranche in N-PORT: 2.4 %).
- NDX on the grid matches the monthly market smiles to 0.8–1.3 pts RMS (|z| ≤ 2), as run A does; the weekly nodes'
  ATM vols are within 0.3 pt of the interpolated input, except the first node (2026-12-28, five sessions): 16.5 %
  against 19.6 %. NIG pieces that short carry more of the variance in the tails.

## Coupled names (2026-12-22, branch claude/coupled-etf)

The test run is now a general mechanism. A name gets `names.parent_name` (Underlyings: "Coupled to") and a Python
strategy script, `strategies/<name>.py` (see strategies/README.md). Fitting a coupled name runs the script on the
parent's latest fit (orchestration/coupled_run.py: run A chain cached per snapshot, NIG sub-stepped paths at the
strategy's dates, conditional call tables, vectorised book in etf/book.py) and stores the smile fitted to the simulated
NAVs as its maturity_params (fit_method "coupled") at the parent's snapshot_ts. The Coupled tab edits the script,
previews or fits, and shows each run. Coupled names are left out of group marks and the dynamics panel.
GPIQ as "sell 5% of the holding in 4-week ATM calls every Friday" from the test ladder gives ATM 17.3 / 19.2 / 19.8 /
20.2 / 20.5 / 20.8% at the six monthlies (NDX 19.6 – 22.7%), 200k paths, 113 s.

## Div repo forwards (2026-12-22, branch claude/div-repo)

GPIQ's chain is too thin for a put-call parity forward, so a forward can instead be built from stored inputs:
discount rates by currency, repo rates (financing over the discount rate) and cash dividends by name, each versioned
with the first snapshot date it applies to (tables `div_repo_versions`, `discount_rates`, `repo_rates`, `divs`;
`names.currency`). Nothing derived is stored: `F(T) = S e^{b(T)T} − Σ D_i e^{b(T)T − b(t_i)t_i}` with `b = r + repo`
and `DF = e^{−r(T)T}` are built when needed from the snapshot's own spot (vol_fitter/div_repo). Calendar time ACT/365
for the rates, business time for the vols.

The switch is explicit: `names.forward_source` = implied (default) | div_repo (Underlyings: "Forward"). On div_repo a
quote fit reprices the snapshot's quotes on the built forward first, and records `maturity_params.forward_source`. Plots
has a view switch (As fitted | Implied | Div repo). A coupled name on div_repo is stored at its **own** latest snapshot
(the parent's newest fit at or before it; smile columns only, its snapshot's spot and implied forwards untouched), so
its quotes and the coupled curve meet in Plots; the Coupled tab shows the model's forward against the div repo's.
Snapshots now keep every quoted expiry's maturity row and quotes even where parity gives no forward (left NULL /
unpriced), so a div repo forward can still price them. The Div repo tab enters the inputs and compares the forwards.

**The coupling model on the marked inputs.** The parent's carry follows the forward its monthlies were fitted on: on
div_repo, `Carry.from_div_repo` takes F and DF from its marked curve, repo and dividends on every calendar day (exact at
ex-dates), and a holder of the index grows at `b = r + repo` (it doesn't lend the index), so the reinvested dividend
yield is `Q(t) = ln S0 + b(t)t − ln F(t)`; on implied, the monthlies as before (holder earns r). A coupled name on
div_repo pays its own marked dividends going ex after its snapshot: the engine adds their ex-dates to the grid and
pays each as the same fraction of the fund on every path, `D · NAV0 / price` index units over the fund's expected NAV
that day, the price being the name's spot at its snapshot (which also scales the surface). The mean payment is D, so
the forward is the cash dividend's; paying D in cash on every path instead drove the worst of 200,000 paths below zero
NAV within six months (2026-12-23, GPIQ at 0.45 a month), which broke the smile fit. The name's own repo enters only its div repo forward, which the Coupled tab compares
against the model's: the gap left is (parent repo − fee − the name's repo) in drift, plus the days between the two
snapshots. `forward_check` is now against the model's own expected NAV (dividends paid, holder's growth, fee).
