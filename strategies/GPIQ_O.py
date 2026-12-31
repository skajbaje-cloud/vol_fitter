"""GPIQ, Nasdaq-100 premium income: long the Nasdaq-100 (modelled as QQQ), sells QQQ calls on part of it every Friday.

Calls are European and cash-settled in the model.
"""
from datetime import date

from vol_fitter.etf.strategy import Call, CoveredCall


class GPIQ(CoveredCall):
    # The fund's calls now, and the day they are complete up to. Update both together: a Friday sale after book_date
    # that has already happened holds the run until it is entered here. Expired calls can stay, they are skipped.
    book_date = None             # e.g. date(2026, 12, 31)
    calls = [
        # weight (- short), QQQ strike in dollars, maturity:
        # Call(-0.0485, 657.50, date(2027, 1, 8)),
    ]

    # Every sale after that.
    sell = 0.05                  # calls on this fraction of the stock holding
    every = "week"               # each Friday
    weeks = 4                    # expiring on the Friday this many weeks later
    strike = 1.00                # at this fraction of QQQ's price that day

    fee = 0.0029                 # expense ratio, per year
