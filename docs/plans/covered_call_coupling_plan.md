# Covered-call ETF surfaces: a multi-expiry coupling of the underlying

## Context

We want vol surfaces for covered-call ETFs (first: GPIQ) built from the surface of their liquid underlying
(NDX / QQQ). A covered-call fund's NAV at a later expiry is a path-dependent function of the underlying at
each roll date: the short calls pay off at the roll, and the next calls are struck and priced then. One
expiry's smile gives only that expiry's marginal. This plan builds a **joint** law across the monthly
expiries that matches each marginal as closely as possible. A later stage runs the fund's trading strategy
(a simple script) over those paths and backs out the ETF's surface.

**This stage:** the coupling only. Marginals from vol_fitter's fitted smiles, a parametric conditional law
for each month's return given a memory state of the path's past returns, per-step calibration, the simulated
paths, and plots.

**Not this stage:** fund rules and the fund-strategy MC, ETF option pricing (American exercise, distributions),
exact repricing of the marginals (martingale optimal transport), a batch over many ETFs.

**Settled decisions**

| Topic | Choice |
|---|---|
| Expiries | Standard monthlies (`expiry_filter.py`, `"monthly"`). Keep weeklies possible: nothing may assume a one-month step |
| Source surface | vol_fitter's own fit: `maturity_params` (forward, T, `sigma_atm, skew, kappa_put, kappa_call, smile_w`) |
| Conditioning variable | A **memory state** `h_k = λ h_{k−1} + Z_{k−1}` of past log returns, one global `λ ∈ [0, 1]` (0: the previous period only, 1: the return since today). Was: the previous period's return (the `λ = 0` case, with a linear variance law) |
| Conditional mean | Dividends/carry don't change: the forward ratio is the conditional mean of the price ratio. Hard martingale constraint (below) |
| Conditional shape | Parametric (NIG). Same skew and excess kurtosis for every step and every conditioning value. Only the scale (the conditional ATM vol level) moves |
| Free parameters | `v0_k` and `c_k`, fitted jointly per step; `λ` global, fitted on top |
| Fit metric | Wasserstein-1 between the modelled and market marginal of the cumulative return, on a trimmed quantile range |
| Exact repricing | Not required; best fit is acceptable |
| Conditional variance | Exponential in the memory state, so positive by construction (the linear law's positivity guard bound `β_k` at every step on .NDX; see *Findings*). The MGF guard stays and must not bind at the accepted fit: raise if it does. Never clip |

## Notation

Snapshot time `T_0`; monthly expiries `T_1 < … < T_n`; forwards `F_k` (from `maturity_params`).
All returns are log returns measured against the forward, so that "no carry surprise" is a statement about 1:

$$
Y_k = \ln\frac{S_{T_k}}{F_k}, \qquad Z_k = Y_k - Y_{k-1} = \ln\frac{S_{T_k}}{S_{T_{k-1}}} - \ln\frac{F_k}{F_{k-1}}, \qquad Y_0 = 0 .
$$

So `Z_1 = Y_1 = X` (today → first expiry) and `Y_k = Z_1 + … + Z_k`.
`τ_k = T_k − T_{k−1}` in the same time measure the smiles were fitted in (variances below are not annualised;
divide by `τ_k` only for display).

## Model

**Step 1** is the market: `Z_1` is drawn from the market marginal of `Y_1` by inverse CDF.

**Step k ≥ 2:** given the path's memory state `h_k = h`,

$$
h_k = \lambda\,h_{k-1} + Z_{k-1}, \qquad h_1 = 0 \quad(\text{so } h_2 = Z_1), \qquad \lambda \in [0, 1],
$$

$$
Z_k = \mu_k(h) + \sigma_k(h)\,\varepsilon_k, \qquad \varepsilon_k \perp (Z_1,\dots,Z_{k-1}),
$$

$$
\sigma_k^2(h) = v_{0,k}\,\frac{e^{c_k (h - \mathbb E[h_k])}}{\mathbb E\bigl[e^{c_k (h_k - \mathbb E[h_k])}\bigr]}, \qquad
\mu_k(h) = -\ln M_\varepsilon\bigl(\sigma_k(h)\bigr),
$$

with expectations over the simulated paths, `ε_k` i.i.d. standardised NIG (mean 0, variance 1, fixed skew `s`
and excess kurtosis `κ`) and `M_ε(u) = E[e^{uε}]` its moment generating function.

- **Memory.** `λ = 0` conditions on the previous period only; `λ = 1` on the cumulative return since today; in
  between, older returns fade geometrically. One `λ` for the whole chain, fitted on top of the per-step fits.
- **Martingale.** `μ_k` is not free: it makes `E[e^{Z_k} | Z_1..Z_{k−1}] = 1`, i.e.
  `E[S_{T_k} | path] = S_{T_{k−1}} · F_k / F_{k−1}`. This is the "dividends don't change" assumption written
  in price space. In log space the conditional mean still moves with `σ_k(h)` (about `−σ_k²(h)/2`): a few bp,
  but leaving it out would put a forward bias into every call the fund writes. `h_k` is a function of the path
  and `ε_k` is independent of the whole past, so the full-path martingale holds.
- **Normalisation** by the sample mean of `e^{c_k(h_k − E[h_k])}` keeps `v_{0,k}` the average conditional
  variance ("the unconditional forward variance"); `c_k` is the log-variance change per unit of `h`.
  `c_k < 0` is the expected sign (a fall raises the next period's vol).
- **Positivity** is by construction; nothing to guard.
- **MGF guard.** `σ_k(h) < a − b` on every path, else `E[e^{Z_k}]` is infinite: a trial that breaks it scores
  `+∞` in the search; at the **accepted** fit it must not bind (largest `σ_k` within 1 % of `a − b`, or a final
  Nelder-Mead vertex that broke it): raise, naming the step, `v_{0,k}`, `c_k` and the path's `h`.
- **Shape.** The conditional law of `Z_k` has the same skew and kurtosis for every `h`; the unconditional
  `Z_k` is a scale mixture of it, so it is close in shape (fatter-tailed when `c_k ≠ 0`).

*Superseded (first implementation):* `σ_k²(z) = v_{0,k} + β_k (z − E[Z_{k−1}])` on the previous return `z`
only, with a positivity guard. On .NDX the guard set `β_k = −v_{0,k}/(max z − E z)` at every step, i.e. one
extreme path chose `β_k`; see *Findings*.

### NIG with given skew and kurtosis

NIG(`a, b, δ, m`) (renamed from the usual α, β so they don't clash with `β_k`), `γ = √(a² − b²)`:

| Moment | Formula |
|---|---|
| mean | `m + δ b / γ` |
| variance | `δ a² / γ³` |
| skew | `3 b / (a √(δγ))` |
| excess kurtosis | `3 (1 + 4 b²/a²) / (δγ)` |
| MGF | `M(u) = exp(m u + δ(γ − √(a² − (b+u)²)))`, finite for `−a − b < u < a − b` |

Given target `(s, κ)` with `κ > 5s²/3` (NIG's admissible region; raise otherwise). *Corrected:* the first draft
said `κ > 4s²/3`, which only makes `q > 0`; `|ρ| < 1` needs `s² q / 9 < 1`, i.e. `κ > 5s²/3` (the inverse-Gaussian
limit `|b| → a`).

```
q   = 3 / (κ − 4 s² / 3)          # q = δγ
ρ   = s √q / 3                    # ρ = b / a, |ρ| < 1 iff κ > 5 s² / 3
a   = √q / (1 − ρ²)               # unit variance
b   = ρ a
γ   = a √(1 − ρ²)
δ   = q / γ
m   = −δ b / γ                    # zero mean
```

Then `M_ε(σ)` is closed form; require `σ_k(h) < a − b` on every path (see *MGF guard* above). Sample `ε` with `scipy.stats.norminvgauss` (its `a, b` are `a·δ, b·δ` in
this parametrisation, `loc = m`, `scale = δ`); check the sample's mean/variance/skew/kurtosis in a test.

**Where `(s, κ)` come from:** fit all four NIG parameters to the market marginal of `Y_1` by W1 over the
trimmed quantile range, and take the fitted NIG's skew and kurtosis. Raw moments of the market density are
not used: kurtosis from a smile is decided by the wings beyond the quotes.
(For weeklies, the source expiry for the shape becomes a setting; default stays the first step.)

## Market marginals from a vol_fitter smile

The smile lives in `z = Φ⁻¹(call delta) = d₁`, with `σ(z) = smile_vol(p, z, w)` from
`smile/delta_smile.py` (positive `z` = low strikes). The strike is explicit, no root-finding:

$$
k(z) = \ln\frac{K}{F} = \tfrac12\,\sigma(z)^2 T - z\,\sigma(z)\sqrt T .
$$

On a fine `z` grid (e.g. 4001 points over `|z| ≤ 6`):

1. `k(z)`; require it strictly decreasing in `z` (else the smile maps two deltas to one strike: raise).
2. Undiscounted Black-76 call `C(k) = N(z) − e^k N(z − σ√T)` and put `P(k)` at `σ(z)`, per unit forward (`d₁ = z`).
3. CDF of `Y = ln(S_T/F)`: `P(Y ≤ k) = 1 + e^{−k} dC/dk = e^{−k} dP/dk`, by finite differences along the grid,
   **on the OTM side** (the put for `k < 0`, the call for `k ≥ 0`). *Corrected:* differencing the call at low
   strikes is dominated by its `e^k` intrinsic, an error of about half the grid step in the CDF (−7.6e-4 at
   `z = 4.5` on .NDX, which looks like butterfly arbitrage and is not).
   Require it non-decreasing within `[0, 1]` (a butterfly arbitrage in the fit otherwise: raise, naming the expiry).
4. Quantile function `G_k⁻¹(u)` by monotone interpolation of (CDF, k). Check `E[e^Y] ≈ 1` and report the gap.

Use the fit's own `T` and `smile_w` (T is in vol_fitter's time measure; `σ²T` is what matters, and the step
variances `v_{0,k}` inherit the same measure). Only `fit_status = "ok"` expiries; a missing monthly is an error,
not a silent skip.

## Simulation and calibration

There is no one-line formula for the marginal of `Y_k` once `k ≥ 3`: `Z_k` depends on `Z_{k−1}`, but `Y_k`
sums the whole path. So we simulate the paths month by month and read each `Y_k` off them.

- **Fixed draws.** `N` paths (default 200 000). Uniforms for `Z_1` and the NIG draws `ε_2..ε_n` are drawn
  once from a seeded generator and never redrawn during calibration (nor between `λ` trials). `v_{0,k}, c_k`
  only rescale and shift `ε_k`, so the objective is a deterministic, smooth-enough function of the parameters.
- **Sequential, per step.** For `k = 2..n`, with steps `1..k−1` already fixed:

  $$
  (v_{0,k}, c_k) = \arg\min\; W_1\bigl(Y_{k-1} + Z_k,\; \text{market } Y_k\bigr) \quad(\lambda \text{ fixed}),
  \qquad
  W_1 \approx \frac1{|I|}\sum_{i\in I}\bigl|\,Y^{\text{model}}_{(i)} - G_k^{-1}(u_i)\bigr|,
  $$

  `u_i = (i − ½)/N`, `I` = the sorted paths with `u_i ∈ [u_lo, 1 − u_lo]` (default `u_lo = 0.005`).
- **Start point:** `c = 0`, `v_0 = Var_mkt[Y_k] − Var_model[Y_{k−1}]` (variances on the trimmed range).
  Optimiser: Nelder-Mead in `(v_0 / v_start, c · sd(h_k))`; any trial that breaks the MGF guard returns `+∞`
  during the search, and the guard must not bind at the **accepted** fit, or the step raises.
- **Outer, `λ`:** minimise `Σ_k W1_k` over `λ ∈ [0, 1]`: a coarse scan at `λ ∈ {0, 0.25, 0.5, 0.75, 1}`, then a
  bounded scalar search (`xatol = 0.01`) within one scan step of the best point; every trial is kept and written
  out (`lambda_scan.csv`) to show how flat the objective is. With fewer than 3 expiries `λ` does not enter.
- **Outputs per step:** `λ`, `v_{0,k}`, `c_k`, the mean conditional vol `√(v_{0,k}/τ_k)`, `W1`, the vol-point
  error of the model's `Y_k` smile against the market smile (price the OTM option off the paths at the
  market's strikes, invert with `pricing/black76_*` **against the paths' own forward** `mean(e^{Y_k})`, RMS and
  max over `|z| ≤ 2`), the skew of `Y_k` inside the trimmed range (market vs model), and `max σ_k / (a − b)`.
  W1 is the objective; the vol error is the number you read. *Corrected:* inverting against a forward of 1
  leaves the paths' Monte-Carlo error in `E[e^Y]` as a kink at `k = 0` where puts give way to calls.

## Package layout (new: `src/vol_fitter/coupling/`)

| Module | Contents |
|---|---|
| `models.py` | Frozen dataclasses: `CouplingConfig` (N, seed, u_lo, z-grid, expiry_filter, `λ` scan, MGF binding margin), `MarketMarginal` (expiry, T, F, k-grid, cdf, quantile fn), `NigShape` (s, κ, a, b, δ, m), `StepFit` (k, τ, v0, c, E[h_k], normaliser, W1, vol_rmse, vol_max, max σ/(a−b), status), `LambdaTrial`, `CouplingResult` (`λ`, `Y`, `H`, trials) |
| `marginals.py` | smile params → `MarketMarginal` (steps 1–4 above) |
| `nig.py` | `(s, κ) ↔ (a, b, δ, m)`, MGF, pdf, sampling; W1 fit of NIG to a `MarketMarginal` |
| `chain.py` | memory update `h_k`, `sigma_k(h)`, `mu_k(h)`, one-step propagation of a path array, the MGF guard |
| `calibrate.py` | the per-step fit at fixed `λ`, the outer `λ` search; returns `CouplingResult` with `Y[N, n]`, `H[N, n]` and the `λ` trials |
| `conditional.py` | `conditional_call(step, shape, h, k_strike)`: `E[(e^{Z_k} − e^{k})⁺ \| h_k = h]` by 1-D quadrature over the NIG pdf. Not used yet; it is the premium the later fund-strategy MC needs at each roll |
| `report.py` | the plots below (matplotlib, PNG to `out/coupling/<name>_<snapshot>/`) |

Script: `scripts/coupling_study.py --underlying .NDX [--snapshot-ts …] [--n-expiries 6] [--paths 200000]
[--lam λ] [--baseline steps.csv] [--allow-mgf-binding]`, reading the latest ok fit from the repository; writes the
per-step table, the `λ` trials and, with `--baseline`, a before/after table (CSVs) and plots. `--allow-mgf-binding`
is for diagnostics only: it accepts (and labels) fits where the MGF guard binds. No DB writes in this stage.

## Plots (the validation for this stage)

Per step `k ≥ 2`, one figure:

1. **Conditional densities** of `Z_k | h_k = h` for `h` at the 1, 10, 25, 50, 75, 90, 99 % quantiles of
   the simulated `h_k`, overlaid (closed-form NIG pdf, shifted and scaled), with each curve's conditional
   vol in the legend.
2. **Conditional vol** `σ_k(h)/√τ_k` against `h`, the density of `h_k` underneath.
3. **Marginal fit:** model vs market `Y_k` as a smile in vol points against `z` (and the difference), W1 and
   vol RMS in the title.

Plus one figure for the shape: market `Y_1` density vs the fitted NIG (log scale, to show the tails), with `s` and `κ`;
one for the `λ` search (`Σ W1` against `λ`); and, with a baseline, a before/after figure (vol RMS per step, and the
trimmed skew of `Y_k`: market, baseline, this run).

## Tests (`tests/test_coupling_*.py`, synthetic only)

- Flat smile → `marginals.py` gives the normal `N(−σ²T/2, σ²T)` to grid accuracy.
- NIG: `(s, κ) → params → moments` round-trips; samples match moments; `M_ε` matches the sample mean of `e^{uε}`.
- Memory: `h_2 = Z_1` for any `λ`; `λ = 0` and `λ = 1` give the previous and the cumulative return.
- Martingale: on simulated paths, mean of `e^{Z_k}` within each decile of `h_k` is 1 within MC error; `v_{0,k}`
  is the mean of `σ_k²` over the paths.
- Recovery: build "market" marginals from the model itself (sample quantiles) with known `(λ, v0_k, c_k)`,
  recalibrate. With `λ` known, `v0_k` (5 %) and `c_k` (20 %) come back. `λ` itself is **not** recovered (see
  *Findings*); only the search mechanics and the `λ = 0` end are tested.
- Guards: `κ ≤ 5s²/3` raises (including the `4/3 … 5/3` band); `σ ≥ a − b` raises; an accepted fit where the MGF
  guard binds raises (NDX-like synthetic smiles).

## Open points / known limits

- **Source underlying.** `american_carry_plan.md` notes that ETF fits (QQQ) are unreliable until American
  carry lands. Use **.NDX** (European, and what GPIQ writes on) until then; QQQ later is a config change.
- **Fixed shape across steps.** Any term structure of forward skew the market implies is absorbed by `c_k` and `λ`.
  Acceptable for this stage; the plots will show whether the marginals still fit.
- **Weeklies.** Nothing above assumes a month: steps are whatever expiries the filter returns. With short steps
  `c_k` is weakly identified (one week adds little skew); per-step fits are kept, and a smoothness penalty on
  `c_k` across steps is the first thing to try if they are noisy.
- **Next stages:** fund-strategy MC on `Y[N, n]` (needs `conditional.py`), ETF option surface back-out with
  distributions and American exercise, optional exact repricing by martingale optimal transport with this
  model as the prior.

## Findings (.NDX, snapshot 2026-12-19 04:15:11, 6 monthlies, 200 000 paths)

NIG shape from the first expiry: `s = −1.738`, `κ = 7.961`.

**Linear law, previous month (first implementation).** The positivity guard set `β_k = −v_{0,k}/(max z − E z)`
at every step: one simulated +27 %…+48 % month (the far call wing of the first marginal) chose `β_k`. Vol RMS over
`|z| ≤ 2` grew 1.35, 2.49, 3.25, 3.84, 4.37 pts (steps 2–6), all of it in the put wing; the trimmed skew of `Y_k`
decayed (−1.10 → −0.68) while the market's grows (−1.41 → −1.61).

**Exponential law with memory (this version).** Fitted `λ = 0.351`; `Σ W1` is flat in `λ` (0.0383 at the best,
0.0403 at `λ = 0`, 0.0404 at `λ = 1`), and a 100 000-path run put the minimum at 0.19.

| step | vol RMS before → after (pts) | max before → after | model skew before → after | market skew |
|---|---|---|---|---|
| 2 | 1.35 → 0.73 | 3.78 → 1.83 | −1.10 → −1.23 | −1.41 |
| 3 | 2.49 → 1.91 | 6.68 → 4.79 | −0.93 → −1.03 | −1.47 |
| 4 | 3.25 → 2.51 | 8.74 → 6.45 | −0.82 → −0.95 | −1.53 |
| 5 | 3.84 → 2.54 | 10.25 → 6.44 | −0.74 → −0.96 | −1.58 |
| 6 | 4.37 → 3.22 | 11.27 → 7.68 | −0.68 → −0.88 | −1.61 |

- The error still grows with horizon, by about a quarter to a third less; the model's skew still decays.
- **The MGF guard binds at every step** (`max σ_k / (a − b) = 1.000`, `c_k` = −5.7, −2.2, −3.3, −6.2, −1.9): W1
  pushes `c_k` until the single most extreme path (`h ≈ −1.1`, a −67 % month from the first marginal's far put
  tail) sits on `a − b`. It is the linear law's problem again, now through the MGF bound instead of positivity.
  The calibration therefore raises by default; the numbers above come from `--allow-mgf-binding`.
- **`λ` is not identified by the marginals.** On synthetic marginals from the model itself, true `λ = 0` is
  fitted at 0.0, true 0.6 at about 0.2, true 1.0 at about 0.6, and the true parameters score a *higher* `Σ W1` than
  the fitted ones on the same draws. With `λ` known, `v_{0,k}` and `c_k` come back to a few per cent.
- Candidate next steps (not decided): a variance law bounded below `(a − b)²` (e.g. a logistic in `h`), or
  bounding the memory state's far tail; information beyond the marginals (forward-start or calendar prices, or a
  prior on `λ`) to pin `λ`.

