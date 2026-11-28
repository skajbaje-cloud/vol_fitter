"""Smile dynamics: the prediction rule, recovery of known coefficients, pruning, and the current-mark query."""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from vol_fitter.db.models import NameRecord
from vol_fitter.dynamics import ALL_GROUPS, DynamicsCoefs, build_changes, estimate_all, predict, z_move
from vol_fitter.dynamics.estimate import fit_pruned
from vol_fitter.orchestration.dynamics_run import to_rows

TRUE = DynamicsCoefs(lam_a=1.7, del_a=0.06, lam_s=0.7, nu_c=0.009, nu_p=0.0)


def test_z_move_and_predict():
    u = z_move(100.0, 99.0, 0.2, 0.25)                    # forward down 1% -> u > 0 (put side)
    assert u == pytest.approx(-math.log(0.99) / 0.1)
    a, s, kp, kc = predict((0.2, 0.03, 0.02, 0.01), u, TRUE)
    assert a == pytest.approx(0.2 + 1.7 * 0.03 * u + 0.06 * u * u)
    assert s == pytest.approx(0.03 + 0.7 * 0.03 * u)
    assert (kp, kc) == pytest.approx((0.02, 0.01 + 0.009 * u))
    assert predict((0.2, 0.03, 0.02, 0.01), 0.0, TRUE) == pytest.approx((0.2, 0.03, 0.02, 0.01))


def _synthetic_fits(seed=7, n_names=3, n_snaps=80) -> pd.DataFrame:
    """Names whose fitted params move exactly as TRUE says, plus small fit noise."""
    rng = np.random.default_rng(seed)
    expiries = {date(2027, m, 15): T for m, T in ((1, 0.1), (2, 0.2), (3, 0.3), (6, 0.55), (9, 0.8), (12, 1.05))}
    t0 = datetime(2026, 11, 2, 9, 0)
    rows = []
    for i in range(n_names):
        lnF = math.log(100.0)
        p = {e: np.array([0.2 + 0.01 * k, 0.03, 0.025, 0.012]) for k, e in enumerate(expiries)}
        for t in range(n_snaps):
            ts = t0 + timedelta(hours=t)
            if t:
                x = rng.normal(0, 0.008)
                lnF += x
                for e, T in expiries.items():
                    u = -x / (p[e][0] * math.sqrt(T))
                    p[e] = np.array(predict(p[e], u, TRUE)) + rng.normal(0, [2e-4, 2e-4, 1e-4, 1e-4])
            for e, T in expiries.items():
                rows.append({"name": f"N{i}", "group_name": "G1", "snapshot_ts": ts, "expiry_date": e, "T": T,
                             "forward": math.exp(lnF), "fit_status": "ok", "sigma_atm": p[e][0], "skew": p[e][1],
                             "kappa_put": p[e][2], "kappa_call": p[e][3]})
    return pd.DataFrame(rows)


def test_recovers_known_coefficients_and_prunes_the_zero_one():
    changes = build_changes(_synthetic_fits())
    assert len(changes) == 3 * 79 * 6
    est = {e.group_name: e for e in estimate_all(changes, p_max=0.01)}
    assert set(est) == {"G1", ALL_GROUPS}
    g = est["G1"]
    assert g.coefs.lam_a == pytest.approx(1.7, rel=0.1)
    assert g.coefs.del_a == pytest.approx(0.06, rel=0.25)
    assert g.coefs.lam_s == pytest.approx(0.7, rel=0.1)
    assert g.coefs.nu_c == pytest.approx(0.009, rel=0.2)
    assert abs(g.coefs.nu_p) < 3e-4                               # true value 0


def test_pruning_drops_an_unrelated_term_and_keeps_a_real_one():
    rng = np.random.default_rng(3)
    n = 2000
    d = pd.DataFrame({"x": rng.normal(size=n), "z": rng.normal(size=n), "cluster": np.arange(n) // 10})
    d["y"] = 0.5 * d["x"] + rng.normal(0, 1.0, n)
    value, se, p = fit_pruned(d, "y", {"real": lambda f: f.x, "noise": lambda f: f.z}, p_max=0.01)
    assert value["real"] == pytest.approx(0.5, abs=0.1) and se["real"] is not None
    assert value["noise"] == 0.0 and se["noise"] is None and p["noise"] > 0.01


def test_failed_fits_and_bad_forwards_are_left_out():
    fits = _synthetic_fits(n_names=1, n_snaps=6)
    fits.loc[fits["snapshot_ts"] == fits["snapshot_ts"].max(), "fit_status"] = "failed"
    assert len(build_changes(fits)) == 4 * 6                     # the last pair has no ok fit at the end
    jump = fits["snapshot_ts"] == sorted(fits["snapshot_ts"].unique())[2]
    fits.loc[jump, "forward"] *= 1.2                             # a 20% "move" is a bad forward
    assert len(build_changes(fits)) == 2 * 6


def test_too_little_data_gives_no_estimate():
    assert estimate_all(build_changes(_synthetic_fits(n_names=1, n_snaps=10))) == []


def test_current_mark_is_each_groups_newest_row(repo):
    repo.get_or_create_name_id(NameRecord(name="DYN.A", chain_ric="0#DYNA*.X"))
    est = estimate_all(build_changes(_synthetic_fits()))
    first, second = datetime(2026, 11, 20, 9, 0), datetime(2026, 11, 28, 9, 0)
    repo.insert_dynamics(to_rows(est, 0.7, 0.01, first))
    newer = to_rows([e for e in est if e.group_name == "G1"], 0.7, 0.01, second)
    newer["lam_a"] = 1.5
    repo.insert_dynamics(newer)
    cur = repo.fetch_current_dynamics().set_index("group_name")
    assert cur.loc["G1", "lam_a"] == pytest.approx(1.5)
    assert pd.Timestamp(cur.loc["G1", "created_ts"]) == pd.Timestamp(second)
    assert pd.Timestamp(cur.loc[ALL_GROUPS, "created_ts"]) == pd.Timestamp(first)
    assert {"G1", ALL_GROUPS} <= set(cur.index)          # other tests share the database, so no exact count
