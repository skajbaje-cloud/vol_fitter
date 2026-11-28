# Smile dynamics in z-space: model to test

How the fitted smile parameters respond to a forward move, measured in z-space. No regime is assumed:
the data place each group and maturity between two endpoints. Nothing here has been run yet.

## Setup

Name $i$, expiry $T$, consecutive snapshots $t-1 \to t$. Fitted parameters $\theta = (a, s, \kappa_p, \kappa_c)$ with

$$
\sigma(z) = a + s\,z + \kappa_p\,(z^+)^2 + \kappa_c\,(z^-)^2, \qquad z = \Phi^{-1}(\Delta_{\text{call}}) = d_1 .
$$

**Driver: the forward move in z.** Where the new ATM point sits on the previous snapshot's z-axis
(all pre-move quantities come from the $t-1$ fit):

$$
u_t = -\,\frac{\Delta \ln F_t}{a_{t-1}\,\sqrt{T_{t-1}}}
$$

$u_t > 0$ when the forward falls (the new ATM point is on the put side), $u_t < 0$ when it rises.
A 1% move is a larger $|u|$ at short maturities, since $u \propto 1/\sqrt{T}$.

**Wing on the move's side:**

$$
\kappa^{\text{side}}_{t-1} =
\begin{cases}
\kappa_{p,\,t-1} & u_t > 0 \\
\kappa_{c,\,t-1} & u_t < 0
\end{cases}
$$

**Endpoints.** If the ATM point slid along the existing smile to $u_t$, then

$$
a_t - a_{t-1} = s_{t-1}\,u_t + \kappa^{\text{side}}_{t-1}\,u_t^2,
\qquad
s_t - s_{t-1} = 2\,\kappa^{\text{side}}_{t-1}\,u_t .
$$

Sticky delta: the parameters don't move (coefficient 0). Sliding along the current skew ("sticky skew"):
coefficient 1. The regressions estimate where the data sit.

## Model

**(1) ATM level**

$$
\Delta a_t = c_a + \lambda_a\, s_{t-1}\,u_t + \gamma_a\, u_t + \delta_a\, u_t^2 + \varepsilon^{a}_t
$$

**(2) Skew**

$$
\Delta s_t = c_s + \lambda_s^{\pm}\; 2\,\kappa^{\text{side}}_{t-1}\,u_t + \mu\,\Delta a_t + \gamma_s\, u_t + \delta_s\, u_t^2 + \varepsilon^{s}_t
$$

**(3) Wings (check only)**

$$
\Delta \kappa_{p,t} = c_p + \nu_p\, u_t + \delta_p\, u_t^2 + \varepsilon^{p}_t,
\qquad
\Delta \kappa_{c,t} = c_c + \nu_c\, u_t + \delta_c\, u_t^2 + \varepsilon^{c}_t
$$

| Term | Meaning |
|---|---|
| $\lambda_a,\ \lambda_s$ | how far along the smile the parameters move: 0 = sticky delta, 1 = slide along the current smile |
| $\lambda_s^{+},\ \lambda_s^{-}$ | separate coefficients for $u_t > 0$ (forward down) and $u_t < 0$ (forward up) |
| $\gamma_a\,u_t,\ \gamma_s\,u_t$ | response to the z-move that does not go through skew or curvature |
| $\delta\,u_t^2$ | response to the size of the move, whatever its sign (e.g. vol up after any large move) |
| $\mu\,\Delta a_t$ | skew moving with the vol level rather than with the forward |
| $c$ | drift; separate values for intraday and overnight changes (absorbs a fixed expiry rolling down the term structure) |

The slide endpoint already has a second-order piece $\kappa^{\text{side}}\,u_t^2$ in the ATM equation.
If $\delta_a \approx \bar\kappa$, the $u^2$ response is just curvature of the slide; a $\delta_a$ well above it is a
genuine "vol up on big moves" effect.

**Maturity dependence of the slide coefficients** (to test whether they are flat):

$$
\lambda_a(T) = \lambda_{a,0} + \lambda_{a,1}\,\ln T,
\qquad
\lambda_s(T) = \lambda_{s,0} + \lambda_{s,1}\,\ln T
$$

## Hypotheses

| | Question | Test |
|---|---|---|
| H1 | Vol beta's T-dependence comes only from skew | $\gamma_a = 0$ and $\lambda_{a,1} = 0$ |
| H2 | Skew beta's T-dependence comes only from curvature | $\gamma_s = 0$ and $\lambda_{s,1} = 0$ |
| H3 | Up and down moves behave alike | $\lambda_s^{+} = \lambda_s^{-}$ (and the same split for $\lambda_a$) |
| H4 | Skew moves with the vol level, beyond the forward | $\mu = 0$ |
| H5 | The z = 0 kink drives H3 | replace $2\kappa^{\text{side}}$ with the spline's at-the-money curvature; does the asymmetry go away? |
| H6 | Size of the move matters, beyond the slide | $\delta_a = \bar\kappa$ (slide only) vs. $\delta_a > \bar\kappa$; $\delta_s = 0$ |

## Single stocks: market vs. own move

With the stock's beta $\beta_i$ to its reference index,

$$
u_t^{\text{mkt}} = -\,\frac{\beta_i\,\Delta \ln F^{\text{idx}}_t}{a_{t-1}\sqrt{T_{t-1}}},
\qquad
u_t^{\text{idio}} = u_t - u_t^{\text{mkt}},
$$

and every term in $u_t$ is split in two, each with its own coefficients, e.g.

$$
\Delta a_t = c_a + \lambda_a^{\text{mkt}} s_{t-1} u_t^{\text{mkt}} + \lambda_a^{\text{idio}} s_{t-1} u_t^{\text{idio}}
+ \gamma_a^{\text{mkt}} u_t^{\text{mkt}} + \gamma_a^{\text{idio}} u_t^{\text{idio}}
+ \delta_a^{\text{mkt}} (u_t^{\text{mkt}})^2 + \delta_a^{\text{idio}} (u_t^{\text{idio}})^2 + \varepsilon^{a}_t .
$$

## Estimation

- One pooled fit per group (Index, US Single, US ETF, Asia Single) over all changes in all expiries, minimising a
  single Huber objective:

  $$
  \hat\beta = \arg\min_\beta \sum_{i,T,t} \rho_H\!\left(\frac{y_{iTt} - x_{iTt}^\top \beta}{\hat\varsigma}\right)
  $$

- Only changes where the fit is `ok` at both snapshots; $T > 0.02$.
- $\Delta \ln F$ from the reference index / spot rather than each expiry's own fitted forward, so forward-fit noise
  does not shrink the betas.
- Standard errors clustered by snapshot time (all expiries share one move per snapshot).
- Splits: intraday vs. overnight, up vs. down markets, T buckets.
- Caveat on (2): fit errors in $a$ and $s$ are correlated, so $\mu$ on the raw $\Delta a_t$ is biased. Robustness
  check: use the fitted $\widehat{\Delta a}_t$ from (1) in its place.

**Output:** $\lambda$, $\gamma$, $\delta$, $\mu$ per group and T bucket, with p-values for H1–H6.
