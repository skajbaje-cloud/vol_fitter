# Smile dynamics in z-space: first results (2026-11-28)

Tests of the model in [spot_vol_dynamics_model.md](spot_vol_dynamics_model.md), equations (1)–(3) and H1–H6.

**Data:** 28,617 expiry-level changes between consecutive snapshots, 77 names, 6 Nov – 28 Nov 2026 (about three
weeks, one market regime). Only changes with an `ok` fit at both ends and $T > 0.02$. Driver $u_t$ from the median
$\Delta\ln F$ across a name's expiries. Huber IRLS; standard errors clustered by 30-minute snapshot time
(Index 191 clusters, US Single 51, US ETF 53, Asia Single 45). In
$\lambda(T) = \lambda_0 + \lambda_1 \ln(T/0.5)$, $\lambda_0$ is the value at $T = 0.5$.
Stars: \* p < 0.05, \*\* p < 0.01, \*\*\* p < 0.001.

## Summary

| | Index | US Single | US ETF | Asia Single |
|---|---|---|---|---|
| $\lambda_a$ (ATM slide, at T = 0.5) | 1.31\*\*\* | 1.09\*\*\* | 0.68\*\*\* | 0.38\*\* |
| $\lambda_{a,1}$ (per unit $\ln T$) | −0.15\*\*\* | −0.08 | −0.15\*\* | −0.05 |
| $\gamma_a$ (direct response to $u$) | 0.014\*\* | 0.048\*\*\* | 0.042\*\*\* | 0.004 |
| $\delta_a$ vs. slide curvature $\bar\kappa$ | 0.076 vs 0.026\*\*\* | 0.091 vs 0.022\*\*\* | 0.038 vs 0.024 | 0.058 vs 0.029\* |
| H1 (skew explains vol beta's T-shape) | rejected, p = 0.0006 | rejected, p < 1e-9 | rejected, p < 1e-8 | not rejected, p = 0.13 |
| H1 using intraday changes only | **holds**: $\lambda_{a,1}$ −0.01, $\gamma_a$ 0.006 (both n.s.) | $\lambda_{a,1}$ −0.01 n.s., $\gamma_a$ 0.043\*\*\* | $\lambda_{a,1}$ +0.06 n.s., $\gamma_a$ 0.041\*\*\* | $\lambda_{a,1}$ +0.16 n.s., $\gamma_a$ 0.001 n.s. |
| $\lambda_s^{+}$ / $\lambda_s^{-}$ (skew slide, F down / F up)† | 0.26\*\* / 0.69\*\* | 1.35\*\*\* / 1.33\*\*\* | 1.80\*\*\* / 1.60\*\*\* | 1.33\*\*\* / 1.05\*\*\* |
| $\mu$ (skew on level)† | 0.10 n.s. | 0.28\* | 0.40 n.s. | −0.15 n.s. |

† With $\Delta a$ replaced by its fitted value from (1); see H4.

## Findings

### H1: does skew explain the T-dependence of the vol beta?

**Indices: yes for intraday moves.** Intraday, $\lambda_a = 1.73 \pm 0.14$ with no maturity slope
($\lambda_{a,1} = -0.006 \pm 0.040$) and no direct term ($\gamma_a = 0.006 \pm 0.006$). The ATM point moves about
1.7 times the slide along the current skew, at every maturity, so the vol beta's T-shape comes entirely from
$s_T / (a_T\sqrt{T})$.

**The rejection over all changes comes from overnight moves.** Overnight, $\lambda_a = 1.06$,
$\lambda_{a,1} = -0.21^{**}$ and $\gamma_a = 0.020^{**}$. The same split appears in every group: the maturity slope
$\lambda_{a,1}$ is never significant intraday and is significantly negative overnight (US Single −0.18\*\*,
US ETF −0.21\*\*\*, Asia Single −0.38\*\*). Overnight, long-dated ATM vol moves less than its skew implies.

By maturity bucket (indices, all changes), $\lambda_a$ is flat at about 1.2–1.5 out to 1.2 years and falls beyond
that ($0.64 \pm 0.35$).

**Single stocks: no.** A direct term remains at every maturity ($\gamma_a \approx 0.03$–$0.05$), intraday as well.
Splitting the move into market and own parts locates it:

| US Single | slide $\lambda_a$ | direct $\gamma_a$ | $\delta_a$ |
|---|---|---|---|
| market part of the move | 0.51\* | 0.095\*\*\* | 0.084\*\*\* |
| own part of the move | 0.26 n.s. | 0.030\*\* | 0.095\*\* |

A stock's ATM vol responds to index moves through a direct channel, not by sliding along its own skew. That is
what you would expect if single-stock vol is driven by index vol, which slides along the *index* skew. Asia Single
shows the same ordering (market $\lambda_a$ 0.83\*\*, own 0.41\*\*).

### H6: the $u^2$ term

$\delta_a$ is about three times the slide's own curvature for indices (0.076 vs 0.026) and US singles (0.091 vs
0.022), and twice it for Asia singles. ATM vol rises on large moves in either direction, well beyond what moving
along a convex smile gives. US ETFs are the exception ($\delta_a \approx \bar\kappa$). In skew, $\delta_s$ is small
(Index −0.012\*, US Single +0.019\*\*).

### H2 and H3: skew's own beta

**Indices.** The skew slides a fraction of the curvature term, with no direct term ($\gamma_s$ n.s. in every
bucket). It is asymmetric: about 0.25 of $2\kappa_p u$ when the forward falls and about 0.7 of $2\kappa_c u$ when
it rises.

| Index, by T | $\lambda_s^{+}$ (F down) | $\lambda_s^{-}$ (F up) | $\gamma_s$ |
|---|---|---|---|
| < 0.15 | 0.03 | 0.50 | +0.025 |
| 0.15–0.35 | 0.38\* | 0.48 | +0.021\*\* |
| 0.35–0.7 | 0.67\*\*\* | 1.27\*\*\* | −0.006 |
| 0.7–1.2 | 0.33\*\* | 0.82\* | +0.008 |
| > 1.2 | 0.56 | 0.87 | +0.008 |

The coefficients drift up with T a little but are noisy. Most of the T-dependence of the skew beta is carried by
$\kappa_T / (a_T\sqrt T)$.

**Single stocks.** $\lambda_s \approx 1$ at the short end, then rising steeply with T (US Single 3.3 at 0.7–1.2,
7.1 beyond). At long maturities $\kappa$ is small (US Single $\bar\kappa$ 0.006 beyond 1.2 years) and long-dated
skew is close to zero, so the curvature term is tiny and the coefficient is poorly determined. Treat the long end
as unresolved. $\gamma_s < 0$ throughout: single-stock skew flattens when the stock falls, beyond what curvature
gives.

### H4: skew moving with the level

On the raw $\Delta a_t$, $\mu \approx 0.19$–$0.28$ with tiny errors in every group. That is the fit errors in $a$
and $s$ moving together, not a market effect. With the fitted $\widehat{\Delta a}_t$ from (1), $\mu$ is not
significant except for US singles (0.28 ± 0.12).

### H5: is the up/down asymmetry an artefact of the kink at z = 0?

**Yes.** For indices (n = 2,698), replace the model slide $2\kappa^{\text{side}}_{t-1} u_t$ with the slope change
measured on the bid-ask spline: $-\big(\sigma'_{\text{spline}}(-u_t) - \sigma'_{\text{spline}}(0)\big)$. The spline's
z is $-z$ in our model, hence the signs.

| Index | $\lambda_s^{+}$ (F down) | $\lambda_s^{-}$ (F up) | equal? | $\lambda_{s,1}$ | $\gamma_s$ |
|---|---|---|---|---|---|
| model slide $2\kappa^{\text{side}} u$ | 0.18\* | 0.60\* | p = 0.034 | −0.07\*\* | 0.009 |
| spline slide | 0.39\*\*\* | 0.33\*\*\* | **p = 0.53** | −0.18\*\*\* | 0.013\*\* |

The spline's slide is a median **0.61×** the model's on the put side and **1.63×** on the call side. The kink at
z = 0 puts too much curvature on the put side near the money ($\kappa_p$ is set by the whole put wing) and too
little on the call side. Measured properly, the skew slides about **0.35** of the way along the smile's curvature,
symmetrically. The slide fraction falls with T ($\lambda_{s,1} = -0.18$\*\*\*), so the skew beta's T-dependence is
not entirely carried by curvature.

This is a model issue as much as a dynamics one. A smooth transition between the two wings at z = 0 (as in the
sigmoid-width study) should remove the artefact from the parametric fit itself.

### Wings (3)

When the forward falls, $\kappa_c$ rises in every group (Index +0.009\*\*\*, US Single +0.018\*\*\*). $\kappa_p$
falls for single stocks (−0.013\*\*\*) and does not move for indices. The model's response therefore also shifts
curvature from the put wing to the call wing on down moves.

## Caveats

- **Three weeks of data in one regime.** All coefficients should be re-estimated on a longer history.
- **Few clusters outside indices** (45–53). Clustered errors with this few clusters are only approximate.
- **Long-dated buckets** for single stocks and ETFs are unreliable (small $\kappa$, near-zero skew, fewer quotes).
- **US ETF market split uses .NDX**, a poor reference for sector ETFs (mean beta 0.25). An S&P 500 name would fix it.
- **Post-close snapshots** (e.g. Thanksgiving half-day) enter as zero-move pairs. They add noise but no bias.
- Pseudo-R² values from different Huber fits are not strictly comparable.

## What this suggests for the model

> Superseded by the simplified model in [spot_vol_dynamics.docx](spot_vol_dynamics.docx), section 8:
> $\Delta a = \lambda_a s u + \delta_a u^2$, $\Delta s = \lambda_s(\kappa_p+\kappa_c)u$, $\Delta\kappa_{c,p} = \nu_{c,p}\,u$,
> at most five parameters per group, terms kept only at $p \le 0.01$ and stable across both halves of the sample.
> The first draft below is kept for reference.

$$
\Delta a_t = c_a + \lambda_a\, s_{t-1} u_t + \delta_a u_t^2 + \gamma^{\text{mkt}}_a u^{\text{mkt}}_t
\quad\text{with } \lambda_a \text{ flat in } T \text{ intraday}
$$

$$
\Delta s_t = c_s + \lambda_s^{\pm}\, 2\kappa^{\text{side}}_{t-1} u_t
$$

- Indices: $\lambda_a \approx 1.7$ intraday, $\delta_a \approx 3\bar\kappa$, $\mu \approx 0$, $\gamma \approx 0$.
  With the model's kinked curvature, $\lambda_s^{+} \approx 0.25$ and $\lambda_s^{-} \approx 0.7$. With the
  spline's measured curvature, a single symmetric $\lambda_s \approx 0.35$ that falls with T (H5).
- Single stocks need the market channel $\gamma^{\text{mkt}}_a$.
- Overnight changes need their own treatment (a separate $\lambda_{a,1}$, or an overnight term-structure factor).
