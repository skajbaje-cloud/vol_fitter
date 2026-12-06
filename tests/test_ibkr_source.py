"""IbkrSource against a fake IB (no gateway needed), and the RIC -> IBKR mapping."""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

from vol_fitter import config
from vol_fitter.snapshot.ib_mapping import dump_ib_contract, parse_ib_contract, resolve_ib_contract, suggest_ib_contract
from vol_fitter.snapshot.sources.base import NameSpec, SourceUnavailableError
from vol_fitter.snapshot.sources.ibkr import IbkrSource, IbkrUnavailableError

SPX = NameSpec(name=".SPX", ib_contract=suggest_ib_contract(".SPX"))


class _FakeIB:
    """Fills every ticker at once: conId 1 is the underlying, others quote from `quotes` (conId -> (bid, ask))."""

    def __init__(self, quotes=None, last=5000.0, market_data_type=3):
        self.quotes, self.last, self.mdt = quotes or {}, last, market_data_type
        self.active, self.cancelled, self.requested_type = set(), [], None

    def reqMarketDataType(self, t):
        self.requested_type = t

    def qualifyContracts(self, c):
        c.conId = 1
        return [c]

    def reqSecDefOptParams(self, symbol, fut_exchange, sec_type, con_id):
        return [SimpleNamespace(exchange="SMART", tradingClass="SPXW", expirations=["20991217", "20991218"], strikes=[]),
                SimpleNamespace(exchange="SMART", tradingClass="SPX", expirations=["20991218"], strikes=[]),
                SimpleNamespace(exchange="CBOE", tradingClass="SPX", expirations=["20991218"], strikes=[])]

    def reqContractDetails(self, opt):
        out = []
        for i, k in enumerate((4900.0, 5000.0)):
            for right in ("C", "P"):
                con = SimpleNamespace(conId=hash((opt.tradingClass, opt.lastTradeDateOrContractMonth, k, right)) % 10**8,
                                      strike=k, right=right, localSymbol=f"{opt.tradingClass} {k}{right}",
                                      lastTradeDateOrContractMonth=opt.lastTradeDateOrContractMonth)
                # AM-settled SPX monthly: last trade the day before the expiry date.
                real = "20991218" if opt.tradingClass == "SPX" else ""
                out.append(SimpleNamespace(contract=con, realExpirationDate=real))
        return out

    def reqMktData(self, con, ticks="", snapshot=False, regulatory=False):
        t = SimpleNamespace(contract=con, bid=None, ask=None, last=None, close=None, histVolatility=None,
                            impliedVolatility=None, marketDataType=self.mdt)
        if con.conId == 1:
            t.last, t.histVolatility = self.last, 0.18
        elif con.conId in self.quotes:
            t.bid, t.ask = self.quotes[con.conId]
        self.active.add(id(con))
        return t

    def cancelMktData(self, con):
        self.cancelled.append(con)
        self.active.discard(id(con))

    def sleep(self, secs):
        pass


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(config, "IB_QUOTE_MIN_WAIT_SEC", 0.0)
    monkeypatch.setattr(config, "IB_QUOTE_SETTLE_SEC", 0.0)
    monkeypatch.setattr(config, "IB_QUOTE_MAX_WAIT_SEC", 0.5)


def test_universe_keeps_first_class_and_uses_real_expiry():
    with IbkrSource(ib=_FakeIB()) as src:
        uni = src.universe(SPX)
    assert set(uni["EXPIR_DATE"]) == {"2099-12-17", "2099-12-18"}
    on_18th = uni[uni["EXPIR_DATE"] == "2099-12-18"]
    assert len(on_18th) == 4 and on_18th["Instrument"].str.startswith("SPX ").all()   # SPX monthly beats SPXW
    assert list(uni.columns[:5]) == ["Instrument", "STRIKE_PRC", "EXPIR_DATE", "PUTCALLIND", "UNDERLYING"]
    assert set(uni["PUTCALLIND"]) == {"CALL", "PUT"} and (uni["exchange"] == "SMART").all()


def test_quotes_one_batch_with_delay_and_missing_sides():
    ib = _FakeIB()
    with IbkrSource(ib=ib, market_data_type=3) as src:
        uni = src.universe(SPX).head(3)
        ib.quotes = {int(uni.con_id.iloc[0]): (10.0, 10.5), int(uni.con_id.iloc[1]): (-1.0, 3.0)}
        batch = src.quotes(SPX, uni)
        spot, vol = src.spot_and_vol(SPX)
    assert ib.requested_type == 3
    assert batch.spot == 5000.0 and batch.delay_sec == 15 * 60
    assert batch.effective_ts == batch.wall_ts - pd.Timedelta(minutes=15)
    assert batch.quotes["BID"].tolist()[:2] == [10.0, pytest.approx(float("nan"), nan_ok=True)]
    assert pd.isna(batch.quotes["BID"].iloc[2]) and pd.isna(batch.quotes["ASK"].iloc[2])   # never quoted
    assert not ib.active                                                               # everything cancelled
    assert (spot, vol) == (5000.0, 0.18)


def test_live_data_has_no_delay():
    ib = _FakeIB(market_data_type=1)
    with IbkrSource(ib=ib, market_data_type=3) as src:
        assert src.quotes(SPX, src.universe(SPX).head(2)).delay_sec == 0


def test_batch_larger_than_lines_is_refused():
    with IbkrSource(ib=_FakeIB(), max_lines=3) as src:
        with pytest.raises(ValueError, match="max 2"):
            src.quotes(SPX, src.universe(SPX))


def test_unreachable_gateway_is_a_source_outage():
    with pytest.raises(IbkrUnavailableError, match="Couldn't connect"):
        with IbkrSource(port=1):
            pass
    assert issubclass(IbkrUnavailableError, SourceUnavailableError)


def test_suggestions_cover_registered_markets():
    assert suggest_ib_contract("0700.HK") == dict(symbol="700", secType="STK", exchange="SEHK", currency="HKD",
                                                  opt_exchange="HKFE", trading_classes=None)
    brk = suggest_ib_contract("BRKb.N")
    assert brk["symbol"] == "BRK B" and brk["trading_classes"] == ["BRKB"] and brk["primaryExchange"] == "NYSE"
    assert suggest_ib_contract("XLK.P")["primaryExchange"] == "ARCA"
    assert suggest_ib_contract(".STOXX50E")["trading_classes"] == ["OESX"]
    assert suggest_ib_contract("RELI.NS") is None


def test_stored_spec_wins_and_bad_json_falls_back():
    stored = dump_ib_contract(dict(symbol="AAPL", secType="STK", exchange="SMART", currency="USD", opt_exchange="CBOE"))
    assert resolve_ib_contract("AAPL.OQ", stored)["opt_exchange"] == "CBOE"
    assert resolve_ib_contract("AAPL.OQ", "{not json")["opt_exchange"] == "SMART"
    assert parse_ib_contract('{"symbol": "X"}') is None
