"""Joint fit: one objective over all expiries (walls + term pull + group band), started from the group median."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from vol_fitter.bidask_fit import BidAskFitter, FitConfig, QuoteClass
from vol_fitter.bidask_fit.outliers import OutlierClassifier, class_array
from vol_fitter.joint_fit import GroupReference, JointConfig, JointFitter, expiries_by_T, start_params
from vol_fitter.smile import DeltaSmileModel

MODEL = DeltaSmileModel()
FITTER = BidAskFitter(FitConfig())
P = np.array([0.20, 0.03, 0.03, 0.01])
NO_REF = GroupReference(None, None)


def frame(T, p, half=0.004, z=np.linspace(-2.0, 2.0, 41), seed=0) -> pd.DataFrame:
    """One expiry's fit frame with the true smile p sitting inside every spread."""
    rng = np.random.default_rng(seed)
    sig = MODEL.vol_at_z(p, z)
    mid = sig + rng.uniform(-0.4, 0.4, len(z)) * half
    delta = norm.cdf(z)
    return pd.DataFrame({
        "instrument": [f"X{T}_{i}" for i in range(len(z))], "expiry": f"E{T}", "T": T,
        "strike": 100 * np.exp(-z * 0.2), "is_call": True, "bid_iv": mid - half, "ask_iv": mid + half,
        "delta": delta, "z": z, "otm_delta": np.minimum(delta, 1 - delta),
    })


def widen(f, side, shift=0.06, half=0.15):
    """Quote `side` of the smile only wide (half-spread `half`) with mids `shift` above the true smile."""
    f = f.copy()
    mid = 0.5 * (f["bid_iv"] + f["ask_iv"]) + shift
    f.loc[side, "bid_iv"], f.loc[side, "ask_iv"] = (mid - half)[side], (mid + half)[side]
    return f


def marks(kp, sd=0.0, n=6, group="G", T=0.5):
    """n names' marks, kappa_put spread evenly around kp (robust sd roughly `sd`)."""
    k = kp + sd * np.linspace(-1.5, 1.5, n) if n > 1 else np.array([kp])
    return pd.DataFrame({"name_id": range(n), "group_name": group, "T": T, "skew": P[1],
                         "kappa_put": k, "kappa_call": P[3], "pct_inside": 1.0})


def joint(frames, ref=NO_REF, cfg=JointConfig()):
    f = pd.concat(frames, ignore_index=True)
    expiries, T = expiries_by_T(f)
    median, sd = ref.at(T)
    out = JointFitter(FITTER, cfg).fit(MODEL, f, start_params(MODEL, f, expiries, T, ref), median, sd)
    return {o.expiry: o.result for o in out}


def alone(f):
    return FITTER.fit(MODEL, f, MODEL.initial_guess(f), MODEL.bounds(), model_penalty=MODEL.positivity_penalty)


def test_empty_put_wing_is_borrowed_from_neighbours():
    frames = [frame(t, P, seed=i) for i, t in enumerate((0.25, 0.5, 1.0))]
    frames[1] = frames[1][frames[1]["z"] <= 0.0].reset_index(drop=True)      # no put wing at all
    res = joint(frames)
    # Alone, the put wing is only pinned through the convexity at the money (kappa_put + kappa_call with the
    # sigmoid join); with its neighbours it is recovered far more closely.
    alone_err, joint_err = abs(alone(frames[1]).p[2] - P[2]), abs(res["E0.5"].p[2] - P[2])
    assert joint_err < 0.004 and alone_err > 5 * joint_err
    assert all(r.pct_inside == 1.0 for r in res.values())


def test_group_median_is_the_start_for_a_wing_no_expiry_quotes():
    frames = [frame(t, P, seed=i)[lambda d: d["z"] <= 0.0] for i, t in enumerate((0.6, 0.8))]   # one T bucket
    res = joint(frames, GroupReference(marks(0.045), "G"))
    for r in res.values():
        assert r.p[2] == pytest.approx(0.045, abs=0.002)


def test_band_pulls_a_noise_driven_wing_back_to_its_edge():
    # Put side quoted only wide, mids 6 vol high: the tie-breaker drags kappa_put up; the band stops it.
    base = [frame(t, P, seed=i) for i, t in enumerate((0.6, 0.8))]
    wide = [widen(f, f["z"] > 0.0) for f in base]
    ref = GroupReference(marks(P[2], sd=0.003), "G")
    edge = P[2] + 2 * ref.sd[3, 2]
    free = joint(wide, ref, JointConfig(lam_band=(0.0,) * 4))
    banded = joint(wide, ref)
    for e in free:
        assert free[e].p[2] > edge + 0.01
        assert edge - 0.002 < banded[e].p[2] < edge + 0.006
        assert banded[e].pct_inside > 0.97


def test_band_costs_nothing_inside_and_tight_quotes_beat_it():
    f = [frame(t, P, seed=i) for i, t in enumerate((0.6, 0.8))]
    inside = joint(f, GroupReference(marks(0.028, sd=0.003), "G"))           # truth within the band
    plain = joint(f)
    for e in plain:
        assert inside[e].p == pytest.approx(plain[e].p, abs=5e-4)      # only the start differs
    far = joint(f, GroupReference(marks(0.0, sd=0.002), "G"))                 # truth far outside, quotes tight
    for e in far:
        assert far[e].p[2] > 0.022
        assert far[e].quotes[["v_ask", "v_bid"]].to_numpy().max() < 0.5


def test_quoted_differences_between_expiries_survive_the_term_pull():
    # Neighbours a month apart with different, tightly quoted put wings: the walls win.
    frames = [frame(t, np.array([0.2, 0.03, k, 0.01]), half=0.003, seed=i)
              for i, (t, k) in enumerate(((0.25, 0.0), (0.33, 0.05), (0.42, 0.0)))]
    res = joint(frames)
    for r in res.values():      # the wall is flat at the edge, so the pull may cost hair-width misses, no more
        assert r.quotes[["v_ask", "v_bid"]].to_numpy().max() < 0.1
    assert res["E0.33"].p[2] - res["E0.25"].p[2] > 0.04


def test_one_result_per_expiry_aligned_with_its_quotes():
    frames = [frame(t, P, seed=i) for i, t in enumerate((1.0, 0.25, 0.5))]
    f = pd.concat(frames, ignore_index=True).sample(frac=1.0, random_state=0).reset_index(drop=True)
    expiries, T = expiries_by_T(f)
    assert list(T) == [0.25, 0.5, 1.0]
    out = JointFitter(FITTER).fit(MODEL, f, start_params(MODEL, f, expiries, T, NO_REF))
    for o in out:
        assert (o.quotes["expiry"] == o.expiry).all()
        assert len(o.result.quotes) == len(o.quotes)
        assert np.allclose(o.result.quotes["model_iv"], MODEL(o.result.p, o.quotes))
        assert "joint" in o.result.flags


def test_group_reference_one_value_per_name_fallback_and_no_atm():
    # Name 0 has ten expiries in the bucket: it still counts once.
    m = pd.concat([marks(0.02, n=1, group="G")] * 10 + [marks(0.04, n=4, group="H")], ignore_index=True)
    m.loc[m["group_name"] == "H", "name_id"] += 100
    ref = GroupReference(m, "G", min_names=4)
    median, sd = ref.at([0.5])
    assert np.isnan(median[0, 0]) and np.isnan(sd[0, 0])
    assert ref.n_names[3, 2] == 5                         # 1 name in G < 4 -> all groups: 1 + 4 names
    assert median[0, 2] == pytest.approx(0.04, abs=0.005)
    assert np.isnan(ref.at([5.0])[0][0, 2])               # no marks in that bucket


def test_outlier_guard_keeps_only_the_crowded_expiry():
    cfg = FitConfig(guard_total=1.0, guard_expiry=0.25)
    classes = class_array(8, QuoteClass.OK)
    classes[[0, 1]] = QuoteClass.OUTLIER.value       # expiry 0: 2 of 4 -> kept
    classes[4] = QuoteClass.OUTLIER.value            # expiry 1: 1 of 4 -> excluded
    exclude, msgs = OutlierClassifier(cfg).guard(classes, np.array([0, 0, 0, 0, 1, 1, 1, 1]))
    assert list(np.flatnonzero(exclude)) == [4]
    assert len(msgs) == 1
