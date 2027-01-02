# Strategy scripts for coupled names

A coupled name (an ETF that runs a strategy on a parent index) has no surface of its own to fit. Its surface is
modelled instead: its strategy script is run on simulated paths of the parent, calibrated to the parent's latest fit.

1. In **Underlyings**, open the name (▾), set **Coupled to** = the parent (e.g. `.NDX`) and save.
2. In **Coupled**, edit its script (`strategies/<name>.py`, `GPIQ.O` → `GPIQ_O.py`). **Preview** runs it and writes
   files only; **Fit** also stores the surface as the name's fit, so Plots and the rest of the console show it.
   The Fit button in Underlyings does the same for one name; *Fit N* on a selection skips a coupled name whose
   parent has no newer fit.
3. To see the name's own quotes against its modelled surface, give it a currency and set **Forward** = Div repo
   (Underlyings), enter its dividends and repo in the **Div repo** tab, and snap it. A Fit then lands on its own latest
   snapshot, on the div repo forward, and the model pays the name's marked dividends (ex after that snapshot, in its
   price there; each as the same fraction of the fund on every path, so the average payment is the amount marked). With Forward = Implied it lands at the parent's snapshot, with no quotes, and pays nothing the script
   doesn't `distribute()`.
4. The parent's carry follows the forward the parent was fitted on: fitted on its div repo, the model drifts the index
   at its marked discount rate + repo and takes its marked dividends; fitted on the implied forward, it uses the
   monthlies' forwards and discount factors.

## The script

One subclass of `vol_fitter.etf.strategy.Strategy`:

```python
from datetime import date
from vol_fitter.etf.strategy import Call, Strategy, fridays


class GPIQ(Strategy):
    fee = 0.0029                 # expense ratio, per year
    surface_expiries = 6         # the surface is read at the parent's first six monthlies
    drop_first_month = False     # True: leave out a parent monthly less than a month away (no coupling, no surface there)
    price = None                 # the fund's price per share today; forwards scale to it (None: index units)
    n_paths = 200_000

    def portfolio(self):         # today's options, besides one index unit per share
        return [Call(-0.0461, 1.00, date(2027, 1, 22))]   # size (- short) as a fraction of the holding, strike / spot

    def trade_dates(self, start, end):
        return fridays(start, end)                         # a holiday moves to the session before

    def trade(self, book):       # on each trade date, after that day's expiring calls have settled
        book.sell_call(notional=0.05 * book.equity, strike=book.spot, expiry=book.friday(4))
```

`trade(book)` runs once per date on **every path at once**: `book.spot`, `book.units`, `book.equity` and `book.nav`
are numpy arrays over paths, and any notional or strike you pass back can be one too.

| `book.` | |
|---|---|
| `date` | the trade date |
| `spot` | the parent's level, per path |
| `units` | index units held per share |
| `equity` | `units * spot` |
| `nav` | equity plus open calls at the model's value (costs extra call tables: prefer `equity`) |
| `options` | open calls: `units` (- short), `strike`, `expiry`, `opened` |
| `sell_call(notional, strike, expiry)` / `buy_call(...)` | notional in index value per share; the premium goes into (comes out of) the index holding |
| `distribute(cash)` | pays cash per share out of the fund |
| `friday(weeks)` | the Friday of this week, `weeks` on, moved back to a session if it's a holiday |
| `session(d)` | `d`, or the session before it |
| `note(name=value)` | adds a column (path mean) to the trade log |

Rules: an expiry must follow from the date alone, never from the path (the engine finds every date it needs with a
dry run first). Options are European, cash-settled calls valued at the model's conditional prices. Dividends of the
parent are reinvested (its marked ones, or the yield its implied forwards imply); the fund holds the index without
lending it, so it grows at r + repo on a div repo parent; the fee comes out of the holding daily. Don't also
`distribute()` the dividends the name has marked: on its div repo forward the engine pays those.
