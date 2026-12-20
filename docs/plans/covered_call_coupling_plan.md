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
| Conditioning variable | A **memory state** `h_k = λ h_{k−1} + Z_{k−1}` of past log returns, one global `λ ∈ [0, 1]` (0: the previous period only, 1: the return since today), **fixed outside the fit** (default 0.35; the outer search is an option). The laws see `h_k` clipped at `E h_k ∓ 4 sd_ref(h_k)`, a fixed level set by the first expiry's ATM vol. Was: the previous period's return (the `λ = 0` case, with a linear variance law) |
| Conditional mean | Dividends/carry don't change: the forward ratio is the conditional mean of the price ratio. Hard martingale constraint (below) |
| Conditional shape | Parametric (NIG), excess kurtosis fixed at the first expiry's. Run A: the skew is fixed too, only the scale moves. Run B: the skew tilts with the state, `s_k(h) = s0 + β_k (clip(h) − E h_k)` |
| Step 1 | The market law of `Y_1` conditioned on `\|z\| ≤ 4` (renormalised), shifted back to `E[e^{Y_1}] = 1` |
| Free parameters | `v0_k`, `c_k` (and `β_k` in run B), fitted jointly per step; `λ` fixed |
| Fit metric | Wasserstein-1 between the modelled and market marginal of the cumulative return, on a trimmed quantile range |
| Exact repricing | Not required; best fit is acceptable |
| Conditional variance | Exponential in the (clipped) memory state, so positive by construction (the linear law's positivity guard bound at every step on .NDX; see *Findings*). The MGF guard (and, in run B, NIG admissibility) must not bind at the accepted fit: raise if it does. The state is clipped inside the laws; the variance itself is never capped |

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

**Step 1** is the market, cut at `|z| ≤ z_cut` (default 4, `z = Φ⁻¹(call delta)`): with `u_a, u_b` the market
CDF at the strikes `k(z = +4)` and `k(z = −4)`, `Z_1 = G_1⁻¹(u_a + (u_b − u_a) U) + shift`, the shift chosen so the
conditioned law has `E[e^{Z_1}] = 1` (computed on a fine probability grid, not on the paths). On .NDX the cut
keeps 0.999955 of the mass and the shift is −1.7e-5. It removes the −67 % months of the first marginal's far put
tail that pinned the MGF guard in the previous version.

**Step k ≥ 2:** given the path's memory state `h_k = h`,

$$
h_k = \lambda\,h_{k-1} + Z_{k-1}, \qquad h_1 = 0 \quad(\text{so } h_2 = Z_1), \qquad \lambda \in [0, 1],
$$

$$
x = \operatorname{clip}(h,\, h_{lo,k},\, h_{hi,k}), \qquad
Z_k = \mu_k(h) + \sigma_k(h)\,\varepsilon_k, \qquad \varepsilon_k = Q_{s_k(h)}(U_k),\; U_k \perp (Z_1,\dots,Z_{k-1}),
$$

$$
\sigma_k^2(h) = v_{0,k}\,\frac{e^{c_k (x - \mathbb E[h_k])}}{\mathbb E\bigl[e^{c_k (x_k - \mathbb E[h_k])}\bigr]}, \qquad
s_k(h) = s_0 + \beta_k\,(x - \mathbb E[h_k]), \qquad
\mu_k(h) = -\ln M_{\varepsilon;\, s_k(h)}\bigl(\sigma_k(h)\bigr),
$$

with expectations over the simulated paths, `h_lo, h_hi = E[h_k] ∓ m · sd_ref(h_k)` (default `m = 4`),
`U_k` uniform, `Q_s` the quantile of the standardised NIG (mean 0, variance 1) with skew `s` and excess kurtosis
`κ0`, and `M_{ε;s}(u) = E[e^{uε}]` its moment generating function. `s_0, κ_0` are the first expiry's NIG fit.
Run A has `β_k = 0`; run B fits it.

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
- **Clip.** Only the variance and skew laws see `x`. The drift uses each path's own `σ_k` (and `s_k`), so the
  martingale is unchanged. The clip is at **fixed** levels: `sd_ref(h_k)` is the state's sd if past returns were
  independent at the first expiry's ATM vol parameter `σ_1`,

  $$
  \operatorname{sd}_{ref}(h_k)^2 = \sigma_1^2 \sum_{j=1}^{k-1} \lambda^{2(k-1-j)} \tau_j
  \qquad(\text{recursively } v_k = \lambda^2 v_{k-1} + \sigma_1^2 \tau_{k-1}),
  $$

  so it does not move with the simulated tail (`clip_vol` overrides `σ_1`). On .NDX (`σ_1 = 19.6 %`, `λ = 0.35`),
  `4 sd_ref` is 0.21–0.27 and clips 1.3–2.4 % of paths below and at most 0.2 % above. *Superseded:* clipping at the
  0.1 % / 99.9 % quantiles of the simulated `h_k` failed, because the chain fattens its own left tail and the clip
  moved out with it (see *Findings*); `h_clip_q` keeps it as an option.
- **Positivity** is by construction; nothing to guard.
- **Guards, per path.** NIG admissibility `|s_k(h)| < √(3κ0/5)` (2.19 on .NDX) and the MGF bound
  `σ_k(h) < a(s_k(h)) − b(s_k(h))`, else `E[e^{Z_k}]` is infinite. A trial that breaks either scores `+∞` in the
  search; at the **accepted** fit neither may bind (largest `σ/(a−b)` or `|s|/√(3κ0/5)` within 1 % of 1, or a final
  Nelder-Mead vertex that broke one): raise, naming the step, the parameters and the path's `h`. With a positive
  skew the MGF bound is low (`a − b ≈ 0.6` at `s = +1.7`), so it matters more in run B.
- **Shape.** Run A: the conditional law of `Z_k` has the same skew and kurtosis for every `h`; the unconditional
  `Z_k` is a scale mixture of it (fatter-tailed when `c_k ≠ 0`). Run B: the skew moves with the state as well.
- **Reading of "skew = β_skew · h_k".** Taken as a tilt around the first-expiry skew, `s_k = s_0 + β_k (x − E h_k)`,
  not `s_k = 0` at `h = 0`: the latter would throw away the one skew the data pins down (`s_0 = −1.74`).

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

- **Fixed draws.** `N` paths (default 200 000). Uniforms `U_1..U_n` are drawn once from a seeded generator and
  never redrawn during calibration (nor between `λ` trials). `ε_k = Q_{s}(U_k)`: with a fixed skew, the exact NIG
  quantile (numerical CDF of the closed-form pdf on `[−80, 80]`, step 0.005). With the skew tilt, a table per step:
  the quantile at each path's `U` on 41 skew nodes spanning 0.999 of the admissible range, with `s_0` a node, and
  linear interpolation in `s` per path. So `β = 0` reproduces run A exactly, and the objective stays deterministic
  and continuous in `β`. Interpolation error: below 0.01 in `ε` on the body even at `|s| = 2.1`, and 4e-6 in
  `E[e^{0.1ε}]`, far below the Monte-Carlo error; the drift stays the exact closed form at `s_k(h)`.
- **Sequential, per step.** For `k = 2..n`, with steps `1..k−1` already fixed:

  $$
  (v_{0,k}, c_k[, \beta_k]) = \arg\min\; W_1\bigl(Y_{k-1} + Z_k,\; \text{market } Y_k\bigr) \quad(\lambda \text{ fixed}),
  \qquad
  W_1 \approx \frac1{|I|}\sum_{i\in I}\bigl|\,Y^{\text{model}}_{(i)} - G_k^{-1}(u_i)\bigr|,
  $$

  `u_i = (i − ½)/N`, `I` = the sorted paths with `u_i ∈ [u_lo, 1 − u_lo]` (default `u_lo = 0.005`).
- **Start point:** `c = 0`, `β = 0`, `v_0 = Var_mkt[Y_k] − Var_model[Y_{k−1}]` (variances on the trimmed range).
  Optimiser: Nelder-Mead in `(v_0 / v_start, c · sd(x_k), β · sd(x_k))`; any trial that breaks a guard returns
  `+∞` during the search, and no guard may bind at the **accepted** fit, or the step raises.
- **`λ`:** fixed outside the fit (`CouplingConfig.lam`, default 0.35), with run A refitted at `λ = 0` and `1` as a
  sensitivity. The marginals do not identify it (see *Findings*). `lam = None` keeps the earlier outer search:
  minimise `Σ_k W1_k` by a coarse scan at `λ ∈ {0, 0.25, 0.5, 0.75, 1}`, then a bounded scalar search
  (`xatol = 0.01`) within one scan step of the best point.
- **Outputs per step:** `λ`, `v_{0,k}`, `c_k`, `β_k`, the clip `h_lo, h_hi`, the range of `s_k`, the mean conditional vol `√(v_{0,k}/τ_k)`, `W1`, the vol-point
  error of the model's `Y_k` smile against the market smile (price the OTM option off the paths at the
  market's strikes, invert with `pricing/black76_*` **against the paths' own forward** `mean(e^{Y_k})`, RMS and
  max over `|z| ≤ 2`), the skew of `Y_k` inside the trimmed range (market vs model), `max σ_k / (a − b)` and
  `max |s_k| / √(3κ0/5)`; for step 1, the cut's kept mass and shift.
  W1 is the objective; the vol error is the number you read. *Corrected:* inverting against a forward of 1
  leaves the paths' Monte-Carlo error in `E[e^Y]` as a kink at `k = 0` where puts give way to calls.

## Package layout (new: `src/vol_fitter/coupling/`)

| Module | Contents |
|---|---|
| `models.py` | Frozen dataclasses: `CouplingConfig` (N, seed, u_lo, z-grid, expiry_filter, `λ` or its scan, binding margin, `z1_cut`, `h_clip_sd`, `clip_vol`, `h_clip_q`, `skew_tilt`, skew nodes), `MarketMarginal` (expiry, T, F, k-grid, cdf, quantile fn), `NigShape` (s, κ, a, b, δ, m), `StepFit` (k, τ, v0, c, β, E[h_k], normaliser, clip, skew range, W1, vol_rmse, vol_max, max σ/(a−b), max \|s\|/bound, status), `LambdaTrial`, `CouplingResult` (`λ`, `Y`, `H`, trials, step-1 shift and mass) |
| `marginals.py` | smile params → `MarketMarginal` (steps 1–4 above) |
| `nig.py` | `(s, κ) ↔ (a, b, δ, m)` (also per path in `s`), MGF and log-MGF, pdf, quantile, sampling; W1 fit of NIG to a `MarketMarginal` |
| `chain.py` | memory update `h_k`, the clipped `State`, `sigma_k`, `skew_k`, `mu_k` with both guards, `Draws` (uniforms → `ε` at a per-path skew), one-step propagation |
| `calibrate.py` | the cut step 1, the per-step fit at fixed `λ`, the optional outer `λ` search; returns `CouplingResult` with `Y[N, n]`, `H[N, n]` |
| `conditional.py` | `conditional_call(step, shape, h, k_strike)`: `E[(e^{Z_k} − e^{k})⁺ \| h_k = h]` by 1-D quadrature over the NIG pdf. Not used yet; it is the premium the later fund-strategy MC needs at each roll |
| `report.py` | the plots below (matplotlib, PNG to `out/coupling/<name>_<snapshot>/`) |

Script: `scripts/coupling_study.py --underlying .NDX [--snapshot-ts …] [--n-expiries 6] [--paths 200000]
[--variants A,B] [--lam 0.35 | --search-lam] [--lam-sensitivity 0,1] [--clip-sd-sensitivity 3,5,6] [--z1-cut 4]
[--h-clip-sd 4 | --h-clip-q 0.001]
[--baseline NAME=steps.csv …] [--allow-mgf-binding]`, reading the latest ok fit from the repository. Runs the
variants in order; in strict mode a variant whose accepted fit has a binding guard stops the script there (later
variants are not run) and prints where it binds. Writes per variant `<variant>_lam<λ>/steps.csv` and step plots,
`lam_sensitivity.csv`, `compare_runs.csv` (per step, the baselines and these runs) and the figures below.
`--allow-mgf-binding` is for diagnostics only: it accepts (and labels) binding fits, and every output file it
writes carries a `_diagnostic` suffix. No DB writes in this stage.

## Plots (the validation for this stage)

Per step `k ≥ 2`, one figure:

1. **Conditional densities** of `Z_k | h_k = h` for `h` at the 1, 10, 25, 50, 75, 90, 99 % quantiles of
   the simulated `h_k`, overlaid (closed-form NIG pdf, shifted and scaled), with each curve's conditional
   vol in the legend.
2. **Conditional vol** `σ_k(h)/√τ_k` against `h`, the density of `h_k` underneath.
3. **Marginal fit:** model vs market `Y_k` as a smile in vol points against `z` (and the difference), W1 and
   vol RMS in the title.

Plus one figure for the shape: market `Y_1` density vs the fitted NIG (log scale, to show the tails), with `s` and `κ`;
one for the `λ` search when it runs (`Σ W1` against `λ`); `smile_T<n>.png`, the last expiry's smile, market (input)
vs each run's paths (output), against log-moneyness and against `z`, with the difference in vol points; and
`surface_<run>.png`, every expiry's smile market vs run overlaid, and the difference as an expiry × `z` heatmap.

## Tests (`tests/test_coupling_*.py`, synthetic only)

- Flat smile → `marginals.py` gives the normal `N(−σ²T/2, σ²T)` to grid accuracy.
- NIG: `(s, κ) → params → moments` round-trips; samples match moments; `M_ε` matches the sample mean of `e^{uε}`.
- Memory: `h_2 = Z_1` for any `λ`; `λ = 0` and `λ = 1` give the previous and the cumulative return.
- Clip: fixed at `E h ∓ half-width` (or at quantiles, not both); `σ_k` flat beyond it. `sd_ref` matches the
  simulated state's sd for independent normal returns at that vol, for `λ = 0, ½, 1`.
- Martingale: on simulated paths, mean of `e^{Z_k}` within each decile of `h_k` is 1 within MC error, with a fixed
  and with a state-dependent skew; `v_{0,k}` is the mean of `σ_k²` over the paths. Within a narrow bucket of `h`,
  the quantiles of `ε` are those of the NIG at the bucket's `s_k`.
- Draw table: `β = 0` gives the fixed-shape draws exactly; between nodes it is within 5e-3 of the exact quantile.
- Step 1: nothing beyond `|z| = 4`, a small shift, `E[e^{Z_1}] = 1`.
- Recovery: build "market" marginals from the model itself (sample quantiles) with known `(λ, v0_k, c_k[, β_k])`,
  recalibrate with `λ` known. `v0_k` (5 %) and `c_k` (20 %) come back; with the skew tilt, `v0_k` (5 %) and `c_k`
  (25 %) do, but `β_k` only weakly: its sign comes back, and across seeds and up to 400 000 paths it scatters by
  about ±0.6 around the truth (−1.5, −1.0, −1.2 came back between −2.1 and −0.5). The test asks for the sign and ±1.
  `λ` itself is **not** recovered (see *Findings*); only the search mechanics and the `λ = 0` end are tested.
- Guards: `κ ≤ 5s²/3` raises (including the `4/3 … 5/3` band) and a per-path skew past the bound raises;
  `σ ≥ a(s) − b(s)` raises; an accepted fit where the MGF guard binds raises (NDX-like synthetic smiles, no cut, no
  clip).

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

**Run A: free `c_k` in the body, cut step 1, clipped state, `λ = 0.35` fixed.** Strict mode **fails at step 4**
(2027-04-16) for every `λ` tried (0, 0.35, 1): `max σ/(a − b) = 1.000` on the path with `h = −1.45` (clipped to
`−0.94`, the 0.1 % quantile of `h_4`), `v_0 = 0.0108`, `c = −6.98`. Steps 2 and 3 pass (`max σ/(a − b)` 0.30, 0.57).
Run B was therefore not run. Why the clip does not hold: it clips at quantiles of the *simulated* state, and the
chain fattens its own left tail. Steep `c_k` (−8.4, −7.8) gives the paths that fell a high vol, so they fall
further; the 0.1 % quantile of `h_k` goes −0.46, −0.69, −0.94, −1.38 (steps 2–5), and at the clip the conditional
variance reaches `(a − b)² = 3.15`, 290 times `v_{0,4}`. The diagnostic run (`--allow-mgf-binding`, binding fits accepted):

| step | `c_k` | vol RMS: linear / memory / A (pts) | max: linear / memory / A | skew of `Y_k`: market / memory / A |
|---|---|---|---|---|
| 2 | −8.44 | 1.35 / 0.73 / 0.38 | 3.78 / 1.83 / 0.73 | −1.41 / −1.23 / −1.43 |
| 3 | −7.75 | 2.49 / 1.91 / 0.76 | 6.68 / 4.79 / 1.63 | −1.47 / −1.03 / −1.52 |
| 4 | −6.98 | 3.25 / 2.51 / 0.71 | 8.74 / 6.45 / 1.53 | −1.53 / −0.95 / −1.48 |
| 5 | −4.58 | 3.84 / 2.54 / 1.03 | 10.25 / 6.44 / 1.60 | −1.58 / −0.96 / −1.33 |
| 6 | −5.53 | 4.37 / 3.22 / 1.42 | 11.27 / 7.68 / 2.37 | −1.61 / −0.88 / −1.28 |

- Free `c_k` fits far better: the model skew of `Y_k` tracks the market through step 4. The error still grows
  with horizon (0.38 → 1.42 pts RMS), more slowly, and the skew falls behind again from step 5, where the
  guard binds and caps `c_k`.
- The mean conditional vol `√(v_{0,k}/τ_k)` is 28–38 % against forward ATM vols of 22–24 %: `v_{0,k}` is the mean
  of a very skewed variance, dominated by the clipped tail.
- `λ` sensitivity (diagnostic): `Σ W1` 0.0226 at `λ = 0`, 0.0225 at 1; vol RMS at step 6 1.18 (`λ = 0`), 1.42
  (0.35), 1.50 (1). All three bind from step 4.
- Fix chosen: clip at a fixed multiple of a reference sd of `h_k` from the first ATM vol (below).

**Run A, fixed clip (`4 sd_ref`), `λ = 0.35`: passes strict at every step.** `max σ/(a − b)` ≤ 0.16. B was then
run, and **fails strict at step 2** on the other guard: NIG admissibility. W1 wants `β_k > 0` (+2.08 at step 2),
i.e. a *steeper* negative skew after falls, and on the clipped low paths `s = −2.17` reaches the lowest skew node
(0.995 of the bound `√(3κ0/5) = 2.19`). With the kurtosis fixed at 7.96, NIG cannot be more skewed. The B numbers
below are diagnostic (binding accepted; steps 2–5 bind, step 6 passes).

| step | `c_k` A | `c_k`, `β_k` B | vol RMS: linear / memory / A / B (pts) | max: memory / A / B | skew of `Y_k`: market / A / B |
|---|---|---|---|---|---|
| 2 | −8.30 | −7.81, +2.08 | 1.35 / 0.73 / 0.55 / 0.35 | 1.83 / 0.92 / 0.71 | −1.41 / −1.40 / −1.40 |
| 3 | −9.13 | −8.45, +1.76 | 2.49 / 1.91 / 0.96 / 0.68 | 4.79 / 2.19 / 1.60 | −1.47 / −1.54 / −1.52 |
| 4 | −9.73 | −9.50, +1.84 | 3.25 / 2.51 / 1.05 / 0.80 | 6.45 / 2.41 / 1.87 | −1.53 / −1.60 / −1.58 |
| 5 | −11.16 | −10.66, +1.89 | 3.84 / 2.54 / 1.18 / 0.96 | 6.44 / 2.60 / 2.24 | −1.58 / −1.67 / −1.65 |
| 6 | −9.82 | −9.64, +1.51 | 4.37 / 3.22 / 1.32 / 1.16 | 7.68 / 3.34 / 3.12 | −1.61 / −1.68 / −1.67 |

- **The put wing now fits.** At the last expiry, A and B are within 0.4 pts of the market for `z > 0` (low
  strikes). What is left, and what still grows with horizon in both A and B, is the **call wing**: for
  `z < −1` the model is 1–4 pts too low at 2027-06-17, as the market smile curls up at high strikes (21 % at
  `z = −2.5`) and the model's does not. NIG at `s = −1.74` has a thin right tail, and `c_k < 0` lowers the vol
  after rallies, which thins it further.
- **B adds a little,** mostly at the near steps (RMS 0.55 → 0.35 at step 2, 1.32 → 1.16 at step 6), and the sign
  of `β_k` is stable across steps (+1.5 … +2.1): after a fall the conditional skew steepens, after a rally it
  flattens (`s` from −2.17 to −1.30). Given how weakly the marginals identify `β` (see *Tests*), read the sign, not
  the size.
- **The skew of `Y_k` now overshoots slightly** (−1.68 vs −1.61 at step 6) where earlier versions undershot.
- **`λ` and the clip multiple (run A, strict, all pass):** `Σ W1` 0.0134 at `λ = 0`, 0.0154 at 0.35, 0.0179 at 1;
  step-6 vol RMS 0.94, 1.32, 1.67. Clip multiple at `λ = 0.35`: step-6 RMS 1.60 (3 sd), 1.32 (4), 1.22 (5), 1.15 (6).
  The marginals now prefer short memory, and a wider clip fits a little better while still passing the guard.
- Candidate next steps (not decided): let the kurtosis move with the skew in B so the NIG can steepen past
  `|s| = 2.19` (e.g. hold `κ − 5s²/3` fixed).

### Conditional smiles and decision (2026-12-20)

An HTML report (`out/coupling/NDX_20261219_041511/coupling_report.html`, not tracked) shows, for every pair of
expiries, the smile of the later one seen at the earlier one as spot at the roll moves from its 1st to 99th
percentile (4 000 nearest paths × 50 inner simulations, common inner draws). It compares linear, memory, A, B and A
at `λ = 0` and `1`, against today's smile at the nearest tenor and against `vol_fitter.dynamics.predict` with the
Index mark (id 7), the latter drawn only for `|u| ≤ 1` because its `u²` term blows up beyond that.

Spot-vol slope near the money (vol pts of ATM vol per 1 % spot move at the roll, moves within ±6 %):

| roll → expiry | linear | memory | A | B | A, `λ = 0` | A, `λ = 1` | measured (instantaneous) |
|---|---|---|---|---|---|---|---|
| 1 → 2 | −0.35 | −0.58 | −0.84 | −0.82 | −0.84 | −0.84 | −1.04 |
| 2 → 3 | −0.13 | −0.16 | −0.66 | −0.62 | −0.60 | −0.70 | −0.70 |
| 3 → 4 | −0.08 | −0.17 | −0.51 | −0.52 | −0.46 | −0.58 | −1.12 |
| 4 → 5 | −0.06 | −0.26 | −0.44 | −0.45 | −0.40 | −0.50 | −1.16 |
| 5 → 6 | −0.05 | −0.06 | −0.36 | −0.36 | −0.34 | −0.43 | −0.87 |
| 1 → 6 | −0.09 | −0.17 | −0.32 | −0.29 | −0.22 | −0.66 | −0.50 |

- A is close to the measured response at the first roll and fades at later ones; `λ` moves the long-horizon
  response by a factor of 3 while the marginals only mildly prefer `λ = 0`. Treat `λ` as model risk: report
  strategy values at `λ = 0, 0.35, 1`.
- **Decision:** run A (fixed clip, `λ = 0.35`) is accepted for the covered-call work. The call-wing miss at the
  longer expiries (1.4–3.3 pts low at 2027-06-17) is accepted as a known limit. B stays diagnostic only.

