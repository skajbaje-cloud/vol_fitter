"""Estimate the smile-dynamics coefficients (one set per name group + a pooled "ALL") and store them.

The newest row of each group is its current mark, read by the console (Plots predicted baseline, Lab).
The Lab's Dynamics view runs the same estimate over a chosen window and can save it.
Model and method: docs/plans/spot_vol_dynamics.docx, section 8.

Usage:
    python scripts/estimate_dynamics.py                      # all history, fits at config.SMILE_SIGMOID_W
    python scripts/estimate_dynamics.py --since 2026-11-01 --until 2026-11-20
    python scripts/estimate_dynamics.py --smile-w 0          # estimate on fits made before the sigmoid join
    python scripts/estimate_dynamics.py --dry-run            # print, store nothing
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vol_fitter import config
from vol_fitter.db.engine import build_engine
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.dynamics import DynamicsCoefs
from vol_fitter.orchestration.dynamics_run import run_dynamics_estimate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--since", default=None, help="first snapshot date to use (default: all history)")
    parser.add_argument("--until", default=None, help="last snapshot date to use, inclusive (default: latest)")
    parser.add_argument("--smile-w", type=float, default=config.SMILE_SIGMOID_W,
                        help="use only fits made with this sigmoid width (default: the current one)")
    parser.add_argument("--p-max", type=float, default=0.01, help="drop terms with a larger p-value")
    parser.add_argument("--dry-run", action="store_true", help="print the estimates, store nothing")
    args = parser.parse_args()

    repo = VolFitterRepository(build_engine())
    since = pd.Timestamp(args.since).to_pydatetime() if args.since else None
    until = pd.Timestamp(args.until).normalize() + pd.Timedelta(days=1, microseconds=-1) if args.until else None
    estimates = run_dynamics_estimate(repo, since, until and until.to_pydatetime(), args.smile_w, args.p_max, write=not args.dry_run)

    print(f"{'group':<14}{'changes':>8}{'names':>6}  " + "".join(f"{k:>18}" for k in DynamicsCoefs.NAMES))
    for e in estimates:
        cells = "".join(f"{getattr(e.coefs, k):>+10.4f} ±{e.se[k]:<6.4f}" if e.se[k] is not None else f"{'pruned':>18}"
                        for k in DynamicsCoefs.NAMES)
        print(f"{e.group_name:<14}{e.n_changes:>8}{e.n_names:>6}  {cells}")
    print("\n(dry run: nothing stored)" if args.dry_run else f"\nstored {len(estimates)} group(s) as the current marks")


if __name__ == "__main__":
    main()
