"""Which LSEG field gives the official close? Prints the candidates side by side for the last sessions. Writes nothing.

Run it once on the Workspace PC, compare with a source you trust, and set CLOSE_FIELD in src/vol_fitter/config.py to the
column that matches (today: TRDPRC_1).

Usage:
    python scripts/close_probe.py                       # GPIQ.O and QQQ.O
    python scripts/close_probe.py QQQI.O .NDX           # any names
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vol_fitter import config
from vol_fitter.snapshot.lseg_client import LsegClient

FIELDS = ("TRDPRC_1", "OFF_CLOSE", "HST_CLOSE", "TR.PriceClose", "TR.PriceClose(Adjusted=0)")


def main() -> None:
    rics = sys.argv[1:] or ["GPIQ.O", "QQQ.O"]
    end = date.today() + timedelta(days=1)
    start = end - timedelta(days=config.CLOSE_LOOKBACK_DAYS)
    with LsegClient(tries=1) as client:
        for ric in rics:
            columns = {}
            for f in FIELDS:                             # one at a time: an unknown field fails the whole request
                try:
                    h = client.history([ric], [f], start, end)
                    columns[f] = h.iloc[:, 0] if h is not None and not h.empty else pd.Series(dtype=float)
                except Exception as exc:
                    print(f"{ric} {f}: {type(exc).__name__}: {str(exc)[:120]}")
            print(f"\n{ric}\n{pd.DataFrame(columns).to_string()}")


if __name__ == "__main__":
    main()
