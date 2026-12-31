"""Which of a fund's calls are still live at a close, which sales its script should already list, and the dates ahead."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta

from vol_fitter.etf.strategy import Call, Strategy, StrategyError

Session = Callable[[date], date]     # a date -> itself if a session, else the session before (etf.parent.preceding_session)

HOLIDAY_ROOM = timedelta(days=7)     # a sale date just after the close can move back onto it when it's a holiday
MAX_STRIKE_RATIO = 3.0               # further than this from the parent's close, a strike is in the wrong units
MAX_WEIGHT = 1.5


def live_calls(strategy: Strategy, close: date, session: Session) -> list[Call]:
    """The listed calls that expire after the close; the others are settled and drop out."""
    return [c for c in strategy.calls if session(c.expiry) > close]


def check_calls(strategy: Strategy, close: date, today: date, spot: float, session: Session) -> None:
    """Raise if the calls can't be what the fund holds: no book_date, or a strike or weight in the wrong units."""
    if strategy.book_date is None:
        raise StrategyError("enter the fund's calls in its script and set book_date to the day they are complete up to")
    if strategy.book_date > today:
        raise StrategyError(f"book_date {strategy.book_date} is in the future")
    for c in live_calls(strategy, close, session):
        if not 1 / MAX_STRIKE_RATIO < c.strike / spot < MAX_STRIKE_RATIO:
            raise StrategyError(f"the {c.expiry} call's strike {c.strike:g} is far from the parent's close {spot:.2f}: "
                                "strikes are in the parent's dollars")
        if abs(c.weight) > MAX_WEIGHT:
            raise StrategyError(f"the {c.expiry} call's weight {c.weight:g} is {c.weight:.0%} of the holding: 4.61% sold is -0.0461")


def missing_sales(strategy: Strategy, close: date, session: Session) -> list[date]:
    """Sessions after book_date, up to and including the close, on which the script sells: calls it should list by now."""
    moved = {session(d) for d in strategy.trade_dates(strategy.book_date, close + HOLIDAY_ROOM)}
    return sorted(d for d in moved if strategy.book_date < d <= close)


def trade_dates(strategy: Strategy, close: date, surface: list[date], session: Session) -> list[date]:
    """The sales to simulate, moved to sessions: after the close, before the last surface date, and after book_date (a
    sale made since the close and already listed isn't made twice)."""
    last, after = max(surface), max(close, strategy.book_date or close)
    return sorted({d for d in map(session, strategy.trade_dates(close, last)) if after < d < last})


def ex_sessions(distributions, close: date, surface: list[date], session: Session) -> dict[date, float]:
    """{session: cash} for the dividends going ex in (close, last surface date], moved to sessions."""
    out: dict[date, float] = {}
    for d, cash in distributions:
        s = session(d)
        if close < s <= max(surface):
            out[s] = out.get(s, 0.0) + float(cash)
    return out
