# Joint fit: one objective over all expiries

Status: **implemented 2026-11-18** (`vol_fitter.joint_fit`, default `run_fit(method="joint")`).
An earlier version with pinned parameters, a group-pull penalty and a per-expiry guard is parked on
branch `joint-fit-pinned`. It was dropped as too complicated.

## The model

Each expiry e (time to expiry T_e) has the usual smile on z = Φ⁻¹(forward call delta):

```
σ_e(z) = a_e + s_e·z + κᵖ_e·(z⁺)² + κᶜ_e·(z⁻)²
```

All expiries of one underlying are fitted together, minimising **one objective**:

```
min over all (a_e, s_e, κᵖ_e, κᶜ_e):

  Σ_e Σ_quotes  w_i · [ wall(x_i) + ε·u_i² ]                                        stay inside bid-ask
+ Σ_e           positivity_e                                                       vol > 1% everywhere
+ Σ_e Σ_k       λᵀ_k · (p_{e+1,k} − p_{e,k})² / ( S_k² · max(ln(T_{e+1}/T_e), 0.01) )    close to neighbours
+ Σ_e Σ_k       λᴳ_k · max(|p_{e,k} − m_k(T_e)| − n·sd_k(T_e), 0)² / S_k²              inside the group band
```

- `wall(x) = e^{2x} − 1 − 2x`, with x the distance outside the spread in half-spreads, capped at 5. It is zero inside.
- `ε·u²` (ε = 0.01, u = distance from the mid in half-spreads) is the tie-breaker inside the spread.
- `w_i = 1/n_e`, so every expiry carries the same total weight.
- **Term pull:** a random walk in ln T, with no shape in T assumed. It extrapolates flat past the last quoted
  expiry. λᵀ = (1e-4, 1e-3, 1e-3, 1e-3) for (a, s, κᵖ, κᶜ), S = 0.01.
- **Group band:** zero within n = 2 (`GROUP_BAND_NSIGMA`) robust standard deviations of yesterday's group median,
  quadratic beyond. Kappas only: λᴳ = (0, 0, 1e-3, 1e-3) (`GROUP_BAND_LAMBDA`; set skew > 0 to band it too).

In code it is bidask_fit run on a "surface model" whose parameter vector stacks every expiry's four parameters,
with the term pull and the band added through bidask_fit's `model_penalty` hook. Outlier classification and the
one refit are bidask_fit's, per expiry. The outlier guard acts per expiry: too many flagged in one expiry
keeps that expiry's quotes, not everyone's.

## Yesterday's group marks: starting point and band

For each T bucket (<1m, 1–3m, 3–6m, 6–12m, >1y) and each of skew, κᵖ, κᶜ:
- Take each group member's latest fit before the snapshot's day, expiries with ≥ 80% inside only.
- Each name contributes **one value**: its median over its expiries in that bucket.
- m = the median of those values, sd = 1.4826 × MAD.
- A bucket with fewer than 4 names (`GROUP_MIN_NAMES`) uses all groups.

Every expiry **starts** at m. a starts from the expiry's own near-the-money quotes, since vol levels differ by name.
The **band** m ± 2·sd costs nothing inside it. It exists to catch wings the quotes leave to noise.

Why a band and not a pull: names differ from their group far more than they move day to day
(see `docs/studies/param_distributions_2026-11-18.md`). A pull toward the median would drag every name toward it.
The band only acts on gross failures and leaves genuine day-to-day moves alone.

## What the band fixes

Example: 2202.HK (wing half-spreads 14–21 vol). A few tight quotes near ATM set the put-wing curvature
through their mids, and the wide wing can't contradict them. κᵖ came out −0.06 one day and +0.01 the next.

Test: 16 names with the widest wing quotes plus 5 liquid ones; snapshots 2026-11-17 vs 11-16. Medians:

| | day-to-day κᵖ / κᶜ, wide names | 2202.HK day-to-day κᵖ | quotes outside by > 0.1 half-spread (wide) | liquid names day-to-day κᵖ / κᶜ |
|---|---|---|---|---|
| no band | 0.64 / 0.34 | 8.86 | 121 | 0.14 / 0.15 |
| **band, λᴳ = 1e-3** | **0.41 / 0.51** | **0.53** | **123** | **0.12 / 0.15** |
| band, λᴳ = 1e-2 | 0.54 / 0.61 | 0.55 | 122 | 0.16 / 0.16 |

- Every strength from 1e-3 to 1e-1 fixes 2202.HK. The weakest is kept.
- Some names' κᶜ moved more with the band. This test overstates that. The 11-16 band was built from only 43 names'
  older fits; the Asia Single 1–3m bucket had 5 names and a ±0.7 vol band, against ±2.5 with full data. With every
  name fitted daily the band hardly moves: Asia Single was identical on 11-17 and 11-18.
- **Watch:** a bucket with few names gives an unreliable, too-narrow band. A minimum band width (e.g. ±1 vol) is the
  simple guard if this shows up.

## Bench (masking test)

`scripts/mask_bench.py`: 816 well-quoted wings over 70 names, hidden three ways, refitted. Median |κ error|
in vol points (p90 in brackets), before the band:

| mask | independent | joint, λᵀ = 1e-4 | **joint, λᵀ = 1e-3** | joint, λᵀ = 1e-2 |
|---|---|---|---|---|
| wing deleted | 1.31 (3.3) | 0.42 (1.3) | **0.33 (1.3)** | 0.36 (1.3) |
| spreads widened 10× | 0.66 (1.8) | 0.35 (1.2) | **0.33 (1.3)** | 0.36 (1.3) |
| bids removed | 1.08 (3.1) | 0.41 (1.2) | **0.36 (1.2)** | 0.35 (1.3) |

- On the real snapshots, the joint fit leaves **fewer** quotes outside than the independent fit: 3,856 vs 4,316
  clearly outside (beyond 0.1 half-spread), out of 49,742.
- The group median alone scores 0.68 (2.0): neighbouring expiries are the better guide when they exist.

With the band (λᴳ = 1e-3; 810 cases): deleted 0.35 (1.3), widened 0.34 (1.3), bids removed 0.38 (1.2).
Without it in the same run: 0.34, 0.33 and 0.37. Quotes clearly outside on the real snapshots: 3,859 vs 3,853. The band
costs nothing measurable where the quotes are good.

## Tried and dropped

- **Fading the tie-breaker for wide quotes** (zero beyond a 4 vol half-spread): about neutral, slightly steadier on
  wide names and slightly worse on the bench. Removed in favour of the band.
- **No tie-breaker at all** (walls + term pull only): day-to-day changes roughly doubled. Inside the spread nothing
  decides, so the result follows the start and the optimizer's path.

## Known limits

- The wall is flat at the spread edge, so the term pull can buy hair-width misses (a few % of a half-spread).
- Speed: dense finite-difference Jacobian, about 2 s for 7 expiries and about 10 s for 22.
- The .HSCE/.HSI front months (tight quotes, 14–47% inside) are a forward/DF issue, not a wing issue.
