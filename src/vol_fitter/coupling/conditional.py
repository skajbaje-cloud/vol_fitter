"""Conditional call on one step, for the later fund-strategy MC (not used in this stage).

  C(h, k) = E[(e^Z_k - e^k)^+ | h_k = h],  Z_k = mu_k(h) + sigma_k(h) eps,  eps ~ NIG(s_k(h), kappa0),
an undiscounted call per unit of S_{T_{k-1}} F_k / F_{k-1}, struck at log-moneyness k against that forward.
"""
from __future__ import annotations

import numpy as np
from scipy.integrate import quad

from vol_fitter.coupling import chain, nig
from vol_fitter.coupling.models import NigShape, StepFit


def conditional_call(step: StepFit, shape: NigShape, h: float, k_strike: float) -> float:
    """h is the path's memory state h_k = lambda h_{k-1} + Z_{k-1} at the roll; shape is the base (s0, kappa0)."""
    x = float(np.clip(h, step.h_lo, step.h_hi))
    sig = float(chain.sigma_k(x, step.v0, step.c, step.h_mean, step.h_norm, step.k))
    s = float(chain.skew_k(x, shape.s, step.beta, step.h_mean))
    mu = float(chain.mu_k(sig, s, shape.kappa, step=step.k))
    sh = nig.shape_from_moments(s, shape.kappa)
    lo = (k_strike - mu) / sig                     # eps above which the call pays

    def integrand(e):                              # in logs: e^(sigma e) overflows where the pdf underflows
        logf = float(nig.logpdf(sh, e))
        return np.exp(mu + sig * e + logf) - np.exp(k_strike + logf)

    val, _ = quad(integrand, lo, np.inf, limit=200, epsabs=1e-12, epsrel=1e-10)
    return float(val)
