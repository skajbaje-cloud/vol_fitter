# Covered-call ETF surfaces: a multi-expiry coupling of the underlying

## Context

We want vol surfaces for covered-call ETFs (first: GPIQ) built from the surface of their liquid underlying
(NDX / QQQ). A covered-call fund's NAV at a later expiry is a path-dependent function of the underlying at
each roll date: the short calls pay off at the roll, and the next calls are struck and priced then. One
expiry's smile gives only that expiry's marginal. This plan builds a **joint** law across the monthly
expiries that matches each marginal as closely as possible. A later stage runs the fund's trading strategy
(a simple script) over those paths and backs out the ETF's surface.

**This stage:** the coupling only. Marginals from vol_fitter's fitted smiles, a parametric conditional law
for each month's return given the previous month's, per-step calibration, the simulated paths, and plots.

**Not this stage:** fund rules and the fund-strategy MC, ETF option pricing (American exercise, distributions),
exact repricing of the marginals (martingale optimal transport), a batch over many ETFs.

**Settled decisions**

| Topic | Choice |
|---|---|
| Expiries | Standard monthlies (`expiry_filter.py`, `"monthly"`). Keep weeklies possible: nothing may assume a one-month step |
| Source surface | vol_fitter's own fit: `maturity_params` (forward, T, `sigma_atm, skew, kappa_put, kappa_call, smile_w`) |
| Conditioning variable | The **previous period's** log return (not the level since today) |
| Conditional mean | Dividends/carry don't change: the forward ratio is the conditional mean of the price ratio. Hard martingale constraint (below) |
| Conditional shape | Parametric (NIG). Same skew and excess kurtosis for every step and every conditioning value. Only the scale (the conditional ATM vol level) moves |
| Free parameters | `v0_k` and `β_k`, fitted jointly per step |
| Fit metric | Wasserstein-1 between the modelled and market marginal of the cumulative return, on a trimmed quantile range |
| Exact repricing | Not required; best fit is acceptable |
| Negative conditional variance | Never clipped. If it happens the fit has gone wrong: raise |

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

**Step k ≥ 2:** given the previous period's return `Z_{k−1} = z`,

$$
Z_k = \mu_k(z) + \sigma_k(z)\,\varepsilon_k, \qquad \varepsilon_k \perp (Z_1,\dots,Z_{k-1}),
$$

$$
\sigma_k^2(z) = v_{0,k} + \beta_k\,\bigl(z - \mathbb E[Z_{k-1}]\bigr), \qquad
\mu_k(z) = -\ln M_\varepsilon\bigl(\sigma_k(z)\bigr),
$$

with `ε_k` i.i.d. standardised NIG (mean 0, variance 1, fixed skew `s` and excess kurtosis `κ`) and
`M_ε(u) = E[e^{uε}]` its moment generating function.

- **Martingale.** `μ_k` is not free: it makes `E[e^{Z_k} | Z_1..Z_{k−1}] = 1`, i.e.
  `E[S_{T_k} | path] = S_{T_{k−1}} · F_k / F_{k−1}`. This is the "dividends don't change" assumption written
  in price space. In log space the conditional mean still moves with `σ_k(z)` (about `−σ_k²(z)/2`): a few bp,
  but leaving it out would put a forward bias into every call the fund writes. Because `ε_k` is independent of
  the whole past, conditioning on `Z_{k−1}` alone is enough for the full-path martingale.
- **Centring** on `E[Z_{k−1}]` (taken from the simulated sample) keeps `v_{0,k}` the average conditional
  variance, so `v_{0,k}` reads as "the unconditional forward variance" and `β_k` as the tilt.
  `β_k < 0` is the expected sign (a down month raises next month's vol).
- **Positivity.** If `σ_k²(z) ≤ 0` for any simulated `z`, raise with the step, `v_{0,k}`, `β_k` and the
  offending `z`. Do not clip.
- **Shape.** The conditional law of `Z_k` has the same skew and kurtosis for every `z`; the unconditional
  `Z_k` is a scale mixture of it, so it is close in shape (slightly fatter-tailed when `β_k ≠ 0`).

### NIG with given skew and kurtosis

NIG(`a, b, δ, m`) (renamed from the usual α, β so they don't clash with `β_k`), `γ = √(a² − b²)`:

| Moment | Formula |
|---|---|
| mean | `m + δ b / γ` |
| variance | `δ a² / γ³` |
| skew | `3 b / (a √(δγ))` |
| excess kurtosis | `3 (1 + 4 b²/a²) / (δγ)` |
| MGF | `M(u) = exp(m u + δ(γ − √(a² − (b+u)²)))`, finite for `−a − b < u < a − b` |

Given target `(s, κ)` with `κ > 4s²/3` (NIG's admissible region; raise otherwise):

```
q   = 3 / (κ − 4 s² / 3)          # q = δγ
ρ   = s √q / 3                    # ρ = b / a, |ρ| < 1
a   = √q / (1 − ρ²)               # unit variance
b   = ρ a
γ   = a √(1 − ρ²)
δ   = q / γ
m   = −δ b / γ                    # zero mean
```

Then `M_ε(σ)` is closed form; require `σ_k(z) < a − b` for every simulated `z` (raise otherwise: the
price ratio would have no mean). Sample `ε` with `scipy.stats.norminvgauss` (its `a, b` are `a·δ, b·δ` in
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
2. Undiscounted Black-76 call `C(k)` at `σ(z)`, per unit forward.
3. CDF of `Y = ln(S_T/F)`: `P(Y ≤ k) = 1 + dC/dK = 1 + e^{−k} dC/dk`, by finite differences along the grid.
   Require it non-decreasing within `[0, 1]` (a butterfly arbitrage in the fit otherwise: raise, naming the expiry).
4. Quantile function `G_k⁻¹(u)` by monotone interpolation of (CDF, k). Check `E[e^Y] ≈ 1` and report the gap.

Use the fit's own `T` and `smile_w` (T is in vol_fitter's time measure; `σ²T` is what matters, and the step
variances `v_{0,k}` inherit the same measure). Only `fit_status = "ok"` expiries; a missing monthly is an error,
not a silent skip.

## Simulation and calibration

There is no one-line formula for the marginal of `Y_k` once `k ≥ 3`: `Z_k` depends on `Z_{k−1}`, but `Y_k`
sums the whole path. So we simulate the paths month by month and read each `Y_k` off them.

- **Fixed draws.** `N` paths (default 200 000). Uniforms for `Z_1` and the NIG draws `ε_2..ε_n` are drawn
  once from a seeded generator and never redrawn during calibration. `v_{0,k}, β_k` only rescale and shift
  `ε_k`, so the objective is a deterministic, smooth-enough function of the two parameters.
- **Sequential, per step.** For `k = 2..n`, with steps `1..k−1` already fixed:

  $$
  (v_{0,k}, \beta_k) = \arg\min\; W_1\bigl(Y_{k-1} + Z_k,\; \text{market } Y_k\bigr),
  \qquad
  W_1 \approx \frac1{|I|}\sum_{i\in I}\bigl|\,Y^{\text{model}}_{(i)} - G_k^{-1}(u_i)\bigr|,
  $$

  `u_i = (i − ½)/N`, `I` = the sorted paths with `u_i ∈ [u_lo, 1 − u_lo]` (default `u_lo = 0.005`).
- **Start point:** `β = 0`, `v_0 = Var_mkt[Y_k] − Var_model[Y_{k−1}]` (variances on the trimmed range).
  Optimiser: Nelder-Mead in `(v_0, β)`; any trial that hits the positivity or MGF guard returns `+∞` during
  the search, but the **accepted** fit must satisfy both, or the step raises.
- **Outputs per step:** `v_{0,k}`, `β_k`, the conditional ATM vol `√(v_{0,k}/τ_k)`, `W1`, and the vol-point
  error of the model's `Y_k` smile against the market smile (price calls off the paths at the market's
  strikes, invert with `pricing/black76_*`, RMS and max over `|z| ≤ 2`). W1 is the objective; the vol error is
  the number you read.

## Package layout (new: `src/vol_fitter/coupling/`)

| Module | Contents |
|---|---|
| `models.py` | Frozen dataclasses: `CouplingConfig` (N, seed, u_lo, z-grid, expiry_filter), `MarketMarginal` (expiry, T, F, k-grid, cdf, quantile fn), `NigShape` (s, κ, a, b, δ, m), `StepFit` (k, τ, v0, β, W1, vol_rmse, vol_max, status), `CouplingResult` |
| `marginals.py` | smile params → `MarketMarginal` (steps 1–4 above) |
| `nig.py` | `(s, κ) ↔ (a, b, δ, m)`, MGF, pdf, sampling; W1 fit of NIG to a `MarketMarginal` |
| `chain.py` | `sigma_k(z)`, `mu_k(z)`, one-step propagation of a path array, guards |
| `calibrate.py` | the per-step fit; returns `CouplingResult` with the path array `Y[N, n]` |
| `conditional.py` | `conditional_call(step, z_prev, k_strike)`: `E[(e^{Z_k} − e^{k})⁺ \| Z_{k−1}=z_prev]` by 1-D quadrature over the NIG pdf. Not used yet; it is the premium the later fund-strategy MC needs at each roll |
| `report.py` | the plots below (matplotlib, PNG to `out/coupling/<name>_<snapshot>/`) |

Script: `scripts/coupling_study.py --underlying .NDX [--snapshot-ts …] [--n-expiries 6] [--paths 200000]`,
reading the latest ok fit from the repository; writes the per-step table (CSV) and plots. No DB writes in
this stage.

## Plots (the validation for this stage)

Per step `k ≥ 2`, one figure:

1. **Conditional densities** of `Z_k | Z_{k−1} = z` for `z` at the 1, 10, 25, 50, 75, 90, 99 % quantiles of
   the simulated `Z_{k−1}`, overlaid (closed-form NIG pdf, shifted and scaled), with each curve's conditional
   ATM vol in the legend.
2. **Conditional vol** `σ_k(z)/√τ_k` against `z`, the density of `Z_{k−1}` shaded underneath.
3. **Marginal fit:** model vs market `Y_k` as a smile in vol points against `z` (and the difference), W1 and
   vol RMS in the title.

Plus one figure for the shape: market `Y_1` density vs the fitted NIG (log scale, to show the tails), with `s` and `κ`.

## Tests (`tests/test_coupling_*.py`, synthetic only)

- Flat smile → `marginals.py` gives the normal `N(−σ²T/2, σ²T)` to grid accuracy.
- NIG: `(s, κ) → params → moments` round-trips; samples match moments; `M_ε` matches the sample mean of `e^{uε}`.
- Martingale: on simulated paths, mean of `e^{Z_k}` within each decile of `Z_{k−1}` is 1 within MC error.
- Recovery: build "market" marginals from the model itself with known `(v0, β)` per step (normal-ish smiles
  fitted to the simulated `Y_k`, or the quantiles directly), recalibrate, recover the parameters.
- Guards: a `β` large enough to make `σ²` negative raises; `κ ≤ 4s²/3` raises.

## Open points / known limits

- **Source underlying.** `american_carry_plan.md` notes that ETF fits (QQQ) are unreliable until American
  carry lands. Use **.NDX** (European, and what GPIQ writes on) until then; QQQ later is a config change.
- **Fixed shape across steps.** Any term structure of forward skew the market implies is absorbed by `β_k`.
  Acceptable for this stage; the plots will show whether the marginals still fit.
- **Weeklies.** Nothing above assumes a month: steps are whatever expiries the filter returns. With short steps
  `β_k` is weakly identified (one week adds little skew); per-step fits are kept, and a smoothness penalty on
  `β_k` across steps is the first thing to try if they are noisy.
- **Next stages:** fund-strategy MC on `Y[N, n]` (needs `conditional.py`), ETF option surface back-out with
  distributions and American exercise, optional exact repricing by martingale optimal transport with this
  model as the prior.
