"""Interactive Brokers (IB Gateway or TWS, through ib_async) as a market data source.

Market data lines cap how many contracts stream at once (config.IB_MAX_LINES), so
quotes() takes at most max_batch options plus the underlying, subscribes them
together, waits until they have quoted, reads them all at one moment and cancels.
Delayed data (market data type 3) is fine: every quote in a batch lags by the same
venue delay, which QuoteBatch.delay_sec carries so snapshot_ts is the market time.
"""
from __future__ import annotations

import asyncio
import math
import time

import pandas as pd

from vol_fitter import config
from vol_fitter.logging_setup import get_logger
from vol_fitter.snapshot.ib_mapping import dump_ib_contract
from vol_fitter.snapshot.sources.base import UNIVERSE_COLUMNS, NameSpec, QuoteBatch, SourceUnavailableError

logger = get_logger(__name__)

_DELAYED_TYPES = (3, 4)


class IbkrUnavailableError(SourceUnavailableError):
    """IB Gateway / TWS couldn't be reached, so no request can be made."""


def _price(x) -> float:
    """A usable price, or NaN: IBKR marks a side with no quote as -1 (or leaves it unset)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return math.nan
    return v if math.isfinite(v) and v > 0 else math.nan


def _first_price(*values) -> float | None:
    return next((v for v in map(_price, values) if not math.isnan(v)), None)


def _spot(t) -> float | None:
    """Last trade, else the bid/ask midpoint, else the previous close."""
    bid, ask = _price(t.bid), _price(t.ask)
    mid = 0.5 * (bid + ask) if not (math.isnan(bid) or math.isnan(ask)) else None
    return _first_price(t.last, mid, t.close)


def _quoted(t) -> bool:
    """Both sides have reported (a value or IBKR's 'no quote')."""
    return t.bid is not None and t.ask is not None


class IbkrSource:
    kind = "ibkr"

    def __init__(self, host: str = config.IB_HOST, port: int = config.IB_PORT, client_id: int = config.IB_CLIENT_ID,
                 market_data_type: int = config.IB_MARKET_DATA_TYPE, max_lines: int = config.IB_MAX_LINES, ib=None):
        self.host, self.port, self.client_id = host, port, client_id
        self.market_data_type = market_data_type
        self.max_batch = max_lines - 1            # one line is the underlying
        self._ib = ib                             # an IB handed in (tests) is connected by its owner
        self._own = ib is None
        self._underlyings: dict[str, object] = {}

    # ---- connection ----

    def __enter__(self) -> "IbkrSource":
        if self._own:
            self._ib = self._connect()
        self._ib.reqMarketDataType(self.market_data_type)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._own and self._ib is not None:
            self._ib.disconnect()
            logger.info("IBKR disconnected")

    def _connect(self):
        try:
            from ib_async import IB
            from ib_async.ib import StartupFetch
        except ImportError as exc:
            raise IbkrUnavailableError("ib_async isn't installed (pip install ib_async).") from exc
        try:                                      # job worker threads have no event loop; ib_async needs one
            asyncio.get_event_loop()
        except RuntimeError:
            asyncio.set_event_loop(asyncio.new_event_loop())
        ib = IB()
        try:
            ib.connect(self.host, self.port, clientId=self.client_id, timeout=config.IB_CONNECT_TIMEOUT_SEC,
                       readonly=True, fetchFields=StartupFetch(0))
        except Exception as exc:
            raise IbkrUnavailableError(
                f"Couldn't connect to IB Gateway/TWS at {self.host}:{self.port} ({exc or type(exc).__name__}). "
                "Check it is running, logged in, and has the API enabled.") from exc
        logger.info("IBKR connected (%s:%s, client %s, market data type %s)",
                    self.host, self.port, self.client_id, self.market_data_type)
        return ib

    # ---- contracts ----

    def _underlying(self, spec: NameSpec):
        c = spec.ib_contract
        if not c:
            raise ValueError(f"{spec.name}: no IBKR contract mapping")
        key = dump_ib_contract(c)
        if key not in self._underlyings:
            from ib_async import Contract
            con = Contract(secType=c["secType"], symbol=c["symbol"], exchange=c["exchange"],
                           currency=c["currency"], primaryExchange=c.get("primaryExchange") or "")
            qualified = self._ib.qualifyContracts(con)
            if not qualified or qualified[0] is None or not getattr(qualified[0], "conId", 0):
                raise ValueError(f"IBKR doesn't recognise {spec.name} as {c}")
            self._underlyings[key] = qualified[0]
        return self._underlyings[key]

    def universe_key(self, spec: NameSpec) -> str:
        c = spec.ib_contract or {}
        classes = "-".join(c.get("trading_classes") or ["all"])
        return f"IBKR_{spec.name}_{c.get('symbol')}_{c.get('opt_exchange')}_{classes}"

    def universe(self, spec: NameSpec) -> pd.DataFrame:
        from ib_async import Option
        und, c = self._underlying(spec), spec.ib_contract
        classes = c.get("trading_classes") or []
        chains = [ch for ch in self._ib.reqSecDefOptParams(und.symbol, "", und.secType, und.conId)
                  if ch.exchange == c["opt_exchange"] and (not classes or ch.tradingClass in classes)]
        if not chains:
            raise ValueError(f"IBKR lists no options for {spec.name} on {c['opt_exchange']} (classes {classes or 'any'})")
        # Listed classes in the order given, so a date two classes share keeps the first (SPX monthly before SPXW).
        chains.sort(key=lambda ch: classes.index(ch.tradingClass) if ch.tradingClass in classes else len(classes))
        today = pd.Timestamp.now().strftime("%Y%m%d")
        rows = []
        for ch in chains:
            for exp in sorted(e for e in ch.expirations if e >= today):
                listing = Option(symbol=und.symbol, lastTradeDateOrContractMonth=exp, exchange=c["opt_exchange"],
                                 currency=c["currency"], tradingClass=ch.tradingClass)
                for d in self._ib.reqContractDetails(listing):
                    k = d.contract
                    # The expiry date, not the last trade date (a day earlier for AM-settled monthlies).
                    expiry = (d.realExpirationDate or k.lastTradeDateOrContractMonth)[:8]
                    rows.append({"Instrument": k.localSymbol or str(k.conId), "STRIKE_PRC": float(k.strike),
                                 "EXPIR_DATE": pd.Timestamp(expiry).date().isoformat(),
                                 "PUTCALLIND": "CALL" if k.right.upper().startswith("C") else "PUT",
                                 "UNDERLYING": spec.name, "con_id": int(k.conId), "exchange": c["opt_exchange"]})
        universe = pd.DataFrame(rows, columns=[*UNIVERSE_COLUMNS, "con_id", "exchange"])
        universe = universe.drop_duplicates(subset=["EXPIR_DATE", "STRIKE_PRC", "PUTCALLIND"], keep="first")
        logger.info("IBKR universe for %s: %d options over %d expiries", spec.name, len(universe),
                    universe["EXPIR_DATE"].nunique())
        return universe.reset_index(drop=True)

    # ---- market data ----

    def _wait(self, tickers: list, dones: list) -> None:
        """Until every ticker is done, or nothing new has come in for a while, or the time limit."""
        start = last_change = time.monotonic()
        last_n = -1
        while True:
            self._ib.sleep(0.1)
            n = sum(1 for t, done in zip(tickers, dones) if done(t))
            now = time.monotonic()
            if n != last_n:
                last_n, last_change = n, now
            if n == len(tickers) or now - start >= config.IB_QUOTE_MAX_WAIT_SEC:
                return
            if now - start >= config.IB_QUOTE_MIN_WAIT_SEC and now - last_change >= config.IB_QUOTE_SETTLE_SEC:
                return

    def _stream(self, contracts: list, generic_ticks: str, dones: list) -> tuple[list, pd.Timestamp]:
        """Subscribe all, wait, read the moment (dones[i] says when contract i has what it needs), cancel all."""
        tickers = [self._ib.reqMktData(con, generic_ticks, False, False) for con in contracts]
        try:
            self._wait(tickers, dones)
            return tickers, pd.Timestamp.now()
        finally:
            for t in tickers:
                self._ib.cancelMktData(t.contract)

    def spot_and_vol(self, spec: NameSpec) -> tuple[float, float]:
        und = self._underlying(spec)
        # 104 = 30-day historical vol, 106 = option implied vol; either sizes the strike window.
        (t,), _ = self._stream([und], "104,106", [lambda x: _spot(x) is not None and x.histVolatility is not None])
        spot, vol = _spot(t), _first_price(t.histVolatility, t.impliedVolatility)
        if spot is None or vol is None:
            raise RuntimeError(f"IBKR: missing spot ({spot}) or vol ({vol}) for {spec.name}")
        return spot, vol

    def quotes(self, spec: NameSpec, rows: pd.DataFrame) -> QuoteBatch:
        from ib_async import Contract
        if len(rows) > self.max_batch:
            raise ValueError(f"{len(rows)} options in one IBKR batch (max {self.max_batch})")
        und = self._underlying(spec)
        options = [Contract(conId=int(r.con_id), exchange=str(r.exchange)) for r in rows.itertuples()]
        tickers, wall_ts = self._stream([und, *options], "",
                                        [lambda x: _spot(x) is not None] + [_quoted] * len(options))
        quotes = pd.DataFrame({"Instrument": rows["Instrument"].to_numpy(),
                               "BID": [_price(t.bid) for t in tickers[1:]],
                               "ASK": [_price(t.ask) for t in tickers[1:]]})
        return QuoteBatch(quotes=quotes, spot=_spot(tickers[0]), wall_ts=wall_ts,
                          delay_sec=self._delay_sec(spec, tickers))

    def _delay_sec(self, spec: NameSpec, tickers: list) -> int:
        reported = [t.marketDataType for t in tickers if t.marketDataType]
        delayed = any(x in _DELAYED_TYPES for x in reported) if reported else self.market_data_type in _DELAYED_TYPES
        if not delayed:
            return 0
        return 60 * config.IB_DELAY_MIN.get(spec.ib_contract["opt_exchange"], config.IB_DELAY_MIN_DEFAULT)
