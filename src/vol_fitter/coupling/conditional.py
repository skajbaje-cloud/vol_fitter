"""Conditional call on one step, for the later fund-strategy MC (not used in this stage).

  C(h, k) = E[(e^Z_k - e^k)^+ | h_k = h],  Z_k = mu_k(h) + sigma_k(h) eps,
an undiscounted call per unit of S_{T_{k-1}} F_k / F_{k-1}, struck at log-moneyness k against that forward.
"""
from __future__ import annotations

import numpy as np
from scipy.integrate import quad

from vol_fitter.coupling import chain, nig
from vol_fitter.coupling.models import NigShape, StepFit


def conditional_call(step: StepFit, shape: NigShape, h: float, k_strike: float) -> float:
    """h is the path's memory state h_k = lambda h_{k-1} + Z_{k-1} at the roll."""
    sig = float(chain.sigma_k(np.array([h]), step.v0, step.c, step.h_mean, step.h_norm, shape, step.k)[0])
    mu = float(chain.mu_k(np.array([sig]), shape)[0])
    lo = (k_strike - mu) / sig                     # eps above which the call pays

    def integrand(e):                              # in logs: e^(sigma e) overflows where the pdf underflows
        logf = float(nig.logpdf(shape, e))
        return np.exp(mu + sig * e + logf) - np.exp(k_strike + logf)

    val, _ = quad(integrand, lo, np.inf, limit=200, epsabs=1e-12, epsrel=1e-10)
    return float(val)
