"""RIC -> IBKR contract spec: the underlying to quote and where its options are listed.

A spec is a small dict, stored as JSON in names.ib_contract:
    symbol, secType ("STK" | "IND"), exchange, currency  -- the underlying
    primaryExchange                                        -- optional, disambiguates SMART stocks/ETFs
    opt_exchange                                           -- where its options are listed
    trading_classes                                        -- optional list; None = every class on opt_exchange
A name with nothing stored uses suggest_ib_contract(ric). The index table and the
HK option exchange are best guesses until scripts/ib_probe.py has confirmed them.
"""
from __future__ import annotations

import json
import re

_INDICES: dict[str, dict] = {
    ".SPX": dict(symbol="SPX", secType="IND", exchange="CBOE", currency="USD", opt_exchange="SMART",
                 trading_classes=["SPX", "SPXW"]),
    ".NDX": dict(symbol="NDX", secType="IND", exchange="NASDAQ", currency="USD", opt_exchange="SMART",
                 trading_classes=["NDX", "NDXP"]),
    ".HSI": dict(symbol="HSI", secType="IND", exchange="HKFE", currency="HKD", opt_exchange="HKFE",
                 trading_classes=["HSI"]),
    ".HSCE": dict(symbol="HSCEI", secType="IND", exchange="HKFE", currency="HKD", opt_exchange="HKFE",
                  trading_classes=["HHI"]),
    ".N225": dict(symbol="N225", secType="IND", exchange="OSE.JPN", currency="JPY", opt_exchange="OSE.JPN",
                  trading_classes=None),
    ".STOXX50E": dict(symbol="ESTX50", secType="IND", exchange="EUREX", currency="EUR", opt_exchange="EUREX",
                      trading_classes=["OESX"]),
    ".KS200": dict(symbol="K200", secType="IND", exchange="KSE", currency="KRW", opt_exchange="KSE",
                   trading_classes=None),
}
# RIC exchange suffix -> IBKR primary exchange, for US stocks and ETFs (quoted SMART).
_US_PRIMARY = {"OQ": "NASDAQ", "O": "NASDAQ", "N": "NYSE", "P": "ARCA", "A": "AMEX", "K": "NYSE"}
REQUIRED_KEYS = ("symbol", "secType", "exchange", "currency", "opt_exchange")


def suggest_ib_contract(ric: str) -> dict | None:
    """Best guess at the IBKR spec for a RIC, or None when the market isn't covered."""
    if ric in _INDICES:
        return dict(_INDICES[ric])
    m = re.fullmatch(r"(\d{1,5})\.HK", ric)
    if m:
        return dict(symbol=str(int(m.group(1))), secType="STK", exchange="SEHK", currency="HKD",
                    opt_exchange="HKFE", trading_classes=None)
    m = re.fullmatch(r"([A-Z]+)([a-z]?)\.([A-Z]+)", ric)
    if m and m.group(3) in _US_PRIMARY:
        root, share_class = m.group(1), m.group(2).upper()
        return dict(symbol=f"{root} {share_class}" if share_class else root, secType="STK", exchange="SMART",
                    currency="USD", primaryExchange=_US_PRIMARY[m.group(3)], opt_exchange="SMART",
                    trading_classes=[root + share_class])
    return None


def parse_ib_contract(text: str | None) -> dict | None:
    """The spec stored in names.ib_contract, or None if empty or unreadable."""
    if not text:
        return None
    try:
        spec = json.loads(text)
    except ValueError:
        return None
    return spec if isinstance(spec, dict) and all(spec.get(k) for k in REQUIRED_KEYS) else None


def dump_ib_contract(spec: dict | None) -> str | None:
    return None if spec is None else json.dumps(spec, separators=(",", ":"), sort_keys=True)


def resolve_ib_contract(ric: str, stored: str | None) -> dict | None:
    """The spec a snapshot uses: the stored one, else the suggestion."""
    return parse_ib_contract(stored) or suggest_ib_contract(ric)
