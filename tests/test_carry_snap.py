"""Carry snap strike picking, window batching, and forwards from the carry snap (no market data needed)."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from vol_fitter.pricing.carry_forward import fit_carry_forwards, weighted_median
from vol_fitter.snapshot.carry_snap import pick_carry, plan_batches, strikes_per_expiry


def _universe(n_expiries: int, strikes=range(50, 151, 5), drop_put_at=None) -> pd.DataFrame:
    rows = []
    for e in range(n_expiries):
        expiry = (date(2027, 1, 15) + timedelta(days=30 * e)).isoformat()
        for k in strikes:
            for is_call in (True, False):
                if not is_call and k == drop_put_at:
                    continue
                rows.append({"Instrument": f"{e}{'C' if is_call else 'P'}{k}", "STRIKE_PRC": float(k),
                             "EXPIR_DATE": expiry, "is_call": is_call, "T": 0.1 + e / 12})
    return pd.DataFrame(rows)


def test_strikes_follow_expiry_count():
    assert strikes_per_expiry(5, 100) == 10          # the rule as specified: 5 expiries -> 10 strikes / 20 options
    assert strikes_per_expiry(5, 99) == 9            # with the underlying on the 100th line
    assert strikes_per_expiry(1, 99) == 49
    assert strikes_per_expiry(80, 99) == 1
    assert strikes_per_expiry(0, 99) == 0


def test_pick_carry_takes_nearest_paired_strikes():
    carry = pick_carry(_universe(5, drop_put_at=100), spot=101.0, budget=99)
    assert len(carry) == 5 * 9 * 2
    first = carry[carry["EXPIR_DATE"] == carry["EXPIR_DATE"].min()]
    assert 100.0 not in set(first["STRIKE_PRC"])     # no put there, so not a pair
    assert set(first["STRIKE_PRC"]) == {80.0, 85.0, 90.0, 95.0, 105.0, 110.0, 115.0, 120.0, 125.0}
    assert (first.groupby("STRIKE_PRC")["is_call"].nunique() == 2).all()


def test_pick_carry_drops_latest_expiries_past_the_budget():
    carry = pick_carry(_universe(60), spot=100.0, budget=99)
    assert carry["EXPIR_DATE"].nunique() == 49 and len(carry) == 98


def test_plan_batches_respects_size_and_keeps_strikes_together():
    window = pd.concat([_universe(1, strikes=range(90, 105, 1)),            # 30 options
                        _universe(3, strikes=np.arange(50.0, 150.0, 0.5)).query("EXPIR_DATE > '2027-02-01'")])
    batches = plan_batches(window, spot=100.0, max_batch=99)
    assert all(len(b) <= 99 for b in batches)
    together = pd.concat(batches)
    assert len(together) == len(window) and together["Instrument"].is_unique
    for b in batches:                                  # a call and its put never land in different batches
        assert (b.groupby(["EXPIR_DATE", "STRIKE_PRC"]).size() == 2).all()
    big = window["EXPIR_DATE"].unique()[1]
    first_with_big = next(b for b in batches if (b["EXPIR_DATE"] == big).any())
    nearest = first_with_big.loc[first_with_big["EXPIR_DATE"] == big, "STRIKE_PRC"]
    assert nearest.min() < 100.0 < nearest.max() and (np.abs(np.log(nearest / 100.0)) < 0.25).all()


def test_plan_batches_one_batch_when_it_fits():
    window = _universe(4)
    assert len(plan_batches(window, spot=100.0, max_batch=3999)) == 1


def _carry_quotes(F: float, DF: float, strikes, expiry=date(2027, 3, 19)) -> pd.DataFrame:
    rows = []
    for k in strikes:
        put = 2.0 + max(k - F, 0)
        call = put + DF * (F - k)
        for is_call, mid in ((True, call), (False, put)):
            rows.append({"instrument": f"{'C' if is_call else 'P'}{k}", "strike": k, "expiry_date": expiry,
                         "T": 0.25, "is_call": is_call, "bid": mid - 0.05, "ask": mid + 0.05})
    return pd.DataFrame(rows)


def test_carry_forward_from_one_pair_with_window_df():
    out = fit_carry_forwards(_carry_quotes(102.0, 0.98, [100.0]), {date(2027, 3, 19): 0.98})
    assert len(out) == 1 and abs(out.loc[0, "forward"] - 102.0) < 1e-9
    assert out.loc[0, "df_source"] == "window" and out.loc[0, "n_pairs"] == 1


def test_carry_forward_fits_df_itself_without_window():
    out = fit_carry_forwards(_carry_quotes(102.0, 0.98, [96.0, 98.0, 100.0, 102.0, 104.0, 106.0]), {})
    assert abs(out.loc[0, "forward"] - 102.0) < 1e-6 and abs(out.loc[0, "discount_factor"] - 0.98) < 1e-6
    assert out.loc[0, "df_source"] == "carry"


def test_carry_forward_skips_expiry_with_one_pair_and_no_df():
    assert fit_carry_forwards(_carry_quotes(102.0, 0.98, [100.0]), {}).empty


def test_weighted_median():
    assert weighted_median(np.array([1.0, 2.0, 10.0]), np.array([1.0, 1.0, 1.0])) == 2.0
    assert weighted_median(np.array([1.0, 2.0, 10.0]), np.array([1.0, 1.0, 5.0])) == 10.0
