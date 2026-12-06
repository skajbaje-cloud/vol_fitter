"""Source order and fallback: ibkr_then_lseg re-takes the whole snapshot from LSEG when IBKR can't deliver."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from vol_fitter import config
from vol_fitter.orchestration.snapshot_run import run_snapshot, snap_with_fallback
from vol_fitter.snapshot.sources import select
from vol_fitter.snapshot.sources.base import NameSpec, QuoteBatch, SourceUnavailableError

EXPIRIES = ["2099-03-20", "2099-06-19"]
STRIKES = [90.0, 95.0, 100.0, 105.0, 110.0]
SPEC = NameSpec(name="ABC.OQ", chain_ric="0#ABC*.U", ib_contract={"symbol": "ABC"})


class FakeSource:
    """Prices every option off F = 101, DF = 0.99; `quoted=False` leaves every quote empty."""

    def __init__(self, kind, max_batch, quoted=True, fail=None):
        self.kind, self.max_batch, self.quoted, self.fail = kind, max_batch, quoted, fail
        self.batch_sizes = []

    def __enter__(self):
        if self.fail:
            raise self.fail
        return self

    def __exit__(self, *exc):
        pass

    def universe_key(self, spec):
        return f"{self.kind}_{spec.name}"

    def universe(self, spec):
        return pd.DataFrame([{"Instrument": f"{self.kind}{e}{cp}{k}", "STRIKE_PRC": k, "EXPIR_DATE": e,
                              "PUTCALLIND": "CALL" if cp == "C" else "PUT", "UNDERLYING": spec.name}
                             for e in EXPIRIES for k in STRIKES for cp in "CP"])

    def spot_and_vol(self, spec):
        return 100.0, 0.25

    def quotes(self, spec, rows):
        self.batch_sizes.append(len(rows))
        put = 3.0 + (rows["STRIKE_PRC"] - 101.0).clip(lower=0)
        mid = put.where(rows["PUTCALLIND"] == "PUT", put + 0.99 * (101.0 - rows["STRIKE_PRC"]))
        bid, ask = (mid - 0.1, mid + 0.1) if self.quoted else (mid * float("nan"),) * 2
        return QuoteBatch(quotes=pd.DataFrame({"Instrument": rows["Instrument"].to_numpy(), "BID": bid.to_numpy(),
                                               "ASK": ask.to_numpy()}),
                          spot=100.0, wall_ts=pd.Timestamp("2099-01-04 10:00:07"),
                          delay_sec=900 if self.kind == "ibkr" else 0)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "UNIVERSE_CACHE_DIR", tmp_path)
    select._down_until.clear()
    yield
    select._down_until.clear()


def _opener(**sources):
    opened = []

    def open_(kind):
        opened.append(kind)
        return sources[kind]
    open_.opened = opened
    return open_


def test_ibkr_kept_when_good():
    ib = FakeSource("ibkr", max_batch=4)
    result = snap_with_fallback(SPEC, "ibkr_then_lseg", opener=_opener(ibkr=ib, lseg=FakeSource("lseg", 3999)))
    assert result.meta.source == "ibkr" and result.meta.fallback_reason is None
    assert result.meta.snapshot_ts == pd.Timestamp("2099-01-04 09:45:07") and result.meta.quote_delay_sec == 900
    assert max(ib.batch_sizes) <= 4 and len(result.batches) == len(ib.batch_sizes)
    assert result.batches[0].kind == "carry" and len(result.carry) == ib.batch_sizes[0] == 4


def test_unreachable_ibkr_falls_back_and_is_skipped_next_time():
    opener = _opener(ibkr=FakeSource("ibkr", 99, fail=SourceUnavailableError("gateway down")),
                     lseg=FakeSource("lseg", 3999))
    first = snap_with_fallback(SPEC, "ibkr_then_lseg", opener=opener)
    assert first.meta.source == "lseg" and "gateway down" in first.meta.fallback_reason
    second = snap_with_fallback(SPEC, "ibkr_then_lseg", opener=opener)
    assert opener.opened == ["ibkr", "lseg", "lseg"] and "unreachable" in second.meta.fallback_reason


def test_unquoted_ibkr_snapshot_fails_quality_and_falls_back():
    result = snap_with_fallback(SPEC, "ibkr_then_lseg",
                                opener=_opener(ibkr=FakeSource("ibkr", 99, quoted=False), lseg=FakeSource("lseg", 3999)))
    assert result.meta.source == "lseg" and "both sides" in result.meta.fallback_reason


def test_ibkr_only_raises_and_needs_mapping():
    with pytest.raises(SourceUnavailableError):
        snap_with_fallback(SPEC, "ibkr", opener=_opener(ibkr=FakeSource("ibkr", 99, fail=SourceUnavailableError("x"))))
    with pytest.raises(ValueError, match="no IBKR contract mapping"):
        snap_with_fallback(NameSpec(name="X"), "ibkr", opener=_opener())
    no_map = snap_with_fallback(NameSpec(name="X", chain_ric="c"), "ibkr_then_lseg",
                                opener=_opener(lseg=FakeSource("lseg", 3999)))
    assert no_map.meta.fallback_reason == "ibkr: no contract mapping"


def test_unknown_mode_is_rejected():
    with pytest.raises(ValueError, match="unknown data source"):
        select.source_order("bloomberg")


def test_run_snapshot_persists_source_batches_and_carry(repo, monkeypatch):
    from vol_fitter.db.models import NameRecord
    repo.get_or_create_name_id(NameRecord(name="ABC.OQ", chain_ric="0#ABC*.U", data_source="ibkr_then_lseg"))
    ib = FakeSource("ibkr", max_batch=8)
    monkeypatch.setattr(select, "open_source", _opener(ibkr=ib, lseg=FakeSource("lseg", 3999)))
    out = run_snapshot(repo, "ABC.OQ")
    name_id = repo.get_name("ABC.OQ").name_id
    snap = repo.fetch_snapshot(name_id, out.snapshot_ts)
    assert snap["source"] == "ibkr" and snap["quote_delay_sec"] == 900 and snap["two_sided_share"] == 1.0
    quotes = repo.fetch_quotes(name_id, out.snapshot_ts)
    assert quotes["batch_no"].min() == 1 and quotes["batch_no"].max() == len(ib.batch_sizes) - 1
    batches = repo.fetch_snapshot_batches(name_id, out.snapshot_ts)
    assert batches["kind"].tolist()[0] == "carry" and len(batches) == out.n_batches
    carry = repo.fetch_carry_maturities(name_id, out.snapshot_ts)
    assert len(carry) == 2 and carry["forward"].sub(101.0).abs().max() < 1e-6
    assert (carry["df_source"] == "window").all() and (carry["spot"] == 100.0).all()
    mats = repo.fetch_maturity_params(name_id, out.snapshot_ts)
    assert mats["batch_spot"].eq(100.0).all() and [d.isoformat() for d in mats["expiry_date"]] == EXPIRIES
    assert out.n_carry_quotes == ib.batch_sizes[0] and out.source == "ibkr"
    assert isinstance(mats["expiry_date"].iloc[0], date)


def test_backfill_cuts_the_carry_snap_out_of_old_quotes(repo, monkeypatch):
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "scripts" / "backfill_carry.py"
    spec = importlib.util.spec_from_file_location("backfill_carry", path)
    backfill = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backfill)

    from vol_fitter.db.models import NameRecord
    repo.get_or_create_name_id(NameRecord(name="OLD.OQ", chain_ric="0#OLD*.U", data_source="lseg"))
    monkeypatch.setattr(select, "open_source", _opener(lseg=FakeSource("lseg", 3999)))
    out = run_snapshot(repo, "OLD.OQ")
    name_id = repo.get_name("OLD.OQ").name_id
    carry, fwd = backfill.backfill_one(repo, name_id, out.snapshot_ts, out.spot)
    assert len(carry) == out.n_carry_quotes and len(fwd) == 2
    assert fwd["forward"].sub(101.0).abs().max() < 1e-6
