import numpy as np
import pytest
from scipy.stats import norm

from vol_fitter.dynamics.model import DynamicsCoefs
from vol_fitter.pricing import black76_formulas
from vol_fitter.pricing.vol_dynamics import VolDynamics, strike_vol
from vol_fitter.smile.delta_smile import sigmoid_h, smile_slope, smile_vol

F, T, DF, W = 100.0, 0.5, 0.98, 0.7
K = np.array([70.0, 85.0, 95.0, 100.0, 105.0, 115.0, 130.0])
IS_CALL = K >= F
SMILE = (0.22, 0.04, 0.012, 0.006)          # atm, skew, kappa_put, kappa_call


def _closed_form_dsigma(vd: VolDynamics) -> np.ndarray:
    """d sigma_K / dF at F0 from the implicit-z formula."""
    a, s, kp, kc = vd.params
    c = vd.coefs
    sig = strike_vol(F, F, K, T, vd)
    rt = np.sqrt(T)
    d1 = np.log(F / K) / (sig * rt) + 0.5 * sig * rt
    z, d2 = d1, d1 - sig * rt
    dk_put = 2 * W * W * sigmoid_h(z / W)
    dk_call = z * z - dk_put
    D = -(c.lam_a * s + c.lam_s * (kp + kc) * z + c.nu_p * dk_put + c.nu_c * dk_call) / (F * a * rt)
    sz = smile_slope(vd.params, z, W)
    return (sz / (F * sig * rt) + D) / (1 + sz * d2 / sig)


def test_strike_vol_at_current_forward_is_the_smile_at_d1():
    vd = VolDynamics(SMILE, DynamicsCoefs(), W)
    sig = strike_vol(F, F, K, T, vd)
    d1 = np.log(F / K) / (sig * np.sqrt(T)) + 0.5 * sig * np.sqrt(T)
    np.testing.assert_allclose(sig, smile_vol(SMILE, d1, W), atol=1e-12)


def test_smile_slope_matches_finite_difference():
    z, h = np.linspace(-3, 3, 13), 1e-6
    for w in (0.0, W):
        fd = (smile_vol(SMILE, z + h, w) - smile_vol(SMILE, z - h, w)) / (2 * h)
        np.testing.assert_allclose(smile_slope(SMILE, z, w), fd, atol=1e-7)


@pytest.mark.parametrize("coefs", [
    DynamicsCoefs(),                                                         # sticky delta
    DynamicsCoefs(lam_a=1.3, del_a=0.08, lam_s=0.4, nu_c=0.01, nu_p=-0.01),
])
def test_delta_vd_matches_closed_form(coefs):
    vd = VolDynamics(SMILE, coefs, W, eps=1e-4)
    sig = strike_vol(F, F, K, T, vd)
    g = black76_formulas.greeks(F, K, T, sig, DF, IS_CALL, vd)
    expected = g["delta"] + g["vega"] * _closed_form_dsigma(vd)
    np.testing.assert_allclose(g["delta_vd"], expected, atol=1e-7)


def test_gamma_vd_picks_up_the_u_squared_term():
    """Flat smile: sigma_K(F) = a + del_a u(F)^2 exactly, so gamma_vd - gamma = vega * 2 del_a / (F a sqrt T)^2."""
    a, del_a = 0.22, 0.08
    flat = (a, 0.0, 0.0, 0.0)
    g0 = black76_formulas.greeks(F, K, T, a, DF, IS_CALL, VolDynamics(flat, DynamicsCoefs(), W, eps=1e-3))
    g1 = black76_formulas.greeks(F, K, T, a, DF, IS_CALL, VolDynamics(flat, DynamicsCoefs(del_a=del_a), W, eps=1e-3))
    np.testing.assert_allclose(g0["gamma_vd"], g0["gamma"], rtol=1e-4)
    np.testing.assert_allclose(g1["gamma_vd"] - g0["gamma_vd"], g0["vega"] * 2 * del_a / (F * a * np.sqrt(T)) ** 2,
                               rtol=1e-3)


def test_gamma_vd_is_the_derivative_of_delta_vd():
    coefs = DynamicsCoefs(lam_a=1.3, del_a=0.08, lam_s=0.4, nu_c=0.01, nu_p=-0.01)
    vd, h = VolDynamics(SMILE, coefs, W, eps=1e-3), 1e-3 * F * np.sqrt(T)
    sig = strike_vol(F, F, K, T, vd)
    gamma_vd = black76_formulas.greeks(F, K, T, sig, DF, IS_CALL, vd)["gamma_vd"]
    # the same path, from closed-form delta and vega at the bumped forwards
    def delta_vd(Fk):
        s = strike_vol(Fk, F, K, T, vd)
        ds = (strike_vol(Fk + h, F, K, T, vd) - strike_vol(Fk - h, F, K, T, vd)) / (2 * h)
        d1 = np.log(Fk / K) / (s * np.sqrt(T)) + 0.5 * s * np.sqrt(T)
        return DF * (norm.cdf(d1) - ~IS_CALL) + DF * Fk * norm.pdf(d1) * np.sqrt(T) * ds
    np.testing.assert_allclose(gamma_vd, (delta_vd(F + h) - delta_vd(F - h)) / (2 * h), rtol=1e-8)


def test_plain_greeks_unchanged_without_vd():
    g = black76_formulas.greeks(F, K, T, 0.2, DF, IS_CALL)
    assert set(g) == {"delta", "gamma", "vega", "theta", "rho"}
