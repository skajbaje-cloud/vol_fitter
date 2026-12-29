"""GPIQ, Nasdaq-100 premium income: long the index, sells calls on x% of the holding every Friday, 4 weeks, ATM.

Stand-in inputs, to be replaced by the fund's real holdings: QQQ is proxied by the parent (NDX, dividends
reinvested), European cash-settled calls, fee 0.29% a year. Distributions: the fund's marked dividends, paid by the
engine when GPIQ.O is on its div repo forward (none on the implied forward).
"""
from datetime import date

from vol_fitter.etf.strategy import Call, Strategy, fridays


class GPIQ(Strategy):
    fee = 0.0029                 # expense ratio, per year
    x = 0.05                     # each Friday: sell calls on this fraction of the index holding
    weeks = 4                    # expiring on the Friday this many weeks on
    surface_expiries = 6         # the surface is read at the parent's first six monthlies

    def portfolio(self):
        """Today's short calls (Y): size as a fraction of the holding, strike as a fraction of today's spot."""
        return [
            Call(-0.0820, 0.98, date(2026, 12, 28)),
            Call(-0.0485, 0.97, date(2027, 1, 8)),
            Call(-0.0545, 0.95, date(2027, 1, 15)),
            Call(-0.0461, 1.00, date(2027, 1, 22)),
        ]

    def trade_dates(self, start, end):
        return fridays(start, end)

    def trade(self, book):
        book.sell_call(notional=self.x * book.equity, strike=book.spot, expiry=book.friday(self.weeks))
