"""HTTP contract for managing names: register, edit, LSEG look-up and chain checks."""
from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from typing import Annotated, Literal
from zoneinfo import available_timezones

from pydantic import AfterValidator, BaseModel, Field

# Strict on purpose: RICs end up inside LSEG search filters, so no quotes or spaces.
RIC_PATTERN = r"^[A-Za-z0-9.^=_\-]{1,32}$"
CHAIN_PATTERN = r"^[A-Za-z0-9.^=_\-#*+:]{1,64}$"

Ric = Field(pattern=RIC_PATTERN)
ExpiryFilter = Literal["all", "monthly"]
DataSource = Literal["lseg", "ibkr", "ibkr_then_lseg"]


class IbContract(BaseModel):
    """IBKR underlying and where its options are listed (snapshot/ib_mapping.py)."""
    symbol: str = Field(min_length=1, max_length=32)
    secType: Literal["STK", "IND"]
    exchange: str = Field(min_length=1, max_length=16)
    currency: str = Field(min_length=3, max_length=3)
    primaryExchange: str | None = Field(default=None, max_length=16)
    opt_exchange: str = Field(min_length=1, max_length=16)
    trading_classes: list[str] | None = Field(default=None, max_length=8)


@lru_cache(maxsize=1)
def _zones() -> frozenset[str]:
    return frozenset(available_timezones())


def _check_zone(v: str | None) -> str | None:
    if v is not None and v not in _zones():
        raise ValueError(f"unknown time zone '{v}' (use an IANA name such as America/New_York)")
    return v


TimeZone = Annotated[str | None, AfterValidator(_check_zone)]


class NameOut(BaseModel):
    name_id: int
    name: str
    chain_ric: str | None
    display_name: str | None
    active: bool
    group_name: str | None = None
    expiry_filter: ExpiryFilter = "all"
    timezone: str | None = None
    last_snapshot_ts: datetime | None = None
    data_source: DataSource | None = None            # None = the server default (config.DATA_SOURCE)
    ib_contract: IbContract | None = None            # as stored; None = use the suggestion
    ib_contract_effective: IbContract | None = None  # what an IBKR snapshot would use (stored, else suggested)


class NameIn(BaseModel):
    name: str = Field(pattern=RIC_PATTERN)
    chain_ric: str = Field(pattern=CHAIN_PATTERN)
    display_name: str | None = Field(default=None, max_length=128)
    group_name: str | None = Field(default=None, max_length=32)
    expiry_filter: ExpiryFilter = "all"
    active: bool = True
    timezone: TimeZone = None
    data_source: DataSource | None = None
    ib_contract: IbContract | None = None


class NamePatch(BaseModel):
    chain_ric: str | None = Field(default=None, pattern=CHAIN_PATTERN)
    display_name: str | None = Field(default=None, max_length=128)
    group_name: str | None = Field(default=None, max_length=32)
    expiry_filter: ExpiryFilter | None = None
    active: bool | None = None
    timezone: TimeZone = None
    data_source: DataSource | None = None   # send null to go back to the server default
    ib_contract: IbContract | None = None   # send null to go back to the suggestion


class LookupRequest(BaseModel):
    rics: list[str] = Field(min_length=1, max_length=60)


class ChainCheckRequest(BaseModel):
    name: str = Field(pattern=RIC_PATTERN)
    chain_ric: str = Field(pattern=CHAIN_PATTERN)


class ChainCandidateOut(BaseModel):
    chain_ric: str
    title: str
    preferred: bool


class NameLookupOut(BaseModel):
    ric: str
    found: bool
    display_name: str | None
    spot: float | None
    currency: str | None
    vol: float | None
    candidates: list[ChainCandidateOut]
    error: str | None
    timezone_guess: str | None = None  # from the RIC; pre-fills the name's time zone
    registered: bool = False          # already in the names table


class ChainCheckOut(BaseModel):
    name: str
    chain_ric: str
    n_options: int
    n_expiries: int
    first_expiry: date | None
    last_expiry: date | None
    strike_min: float | None
    strike_max: float | None
    underlying_match: float | None
    duration_sec: float
