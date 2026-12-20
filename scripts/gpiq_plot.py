"""Plots for the GPIQ test run: GPIQ smiles (simulated, and vol_fitter's fit) against NDX's, per expiry, and the ATM
term structures. Reads out/gpiq/<run>/gpiq_surface.json; writes gpiq_smiles.png and gpiq_atm_term.png beside it.

Usage: python scripts/gpiq_plot.py out/gpiq/NDX_20261219_041511_test
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from vol_fitter.coupling.marginals import strike_of_z  # noqa: E402

GPIQ, NDX, INK2, GRID = "#257de0", "#191919", "#666666", "#e7e7e7"


def main(run: Path) -> None:
    d = json.loads((run / "gpiq_surface.json").read_text())
    ex = d["expiries"]
    z = np.linspace(-2.5, 2.5, 101)
    fig, axes = plt.subplots(2, 3, figsize=(13, 7.5), sharey=True)
    for ax, e in zip(axes.ravel(), ex):
        T, w = e["T"], e["w"]
        k_g, v_g = strike_of_z(e["params"], z, w, T)
        k_n, v_n = strike_of_z(e["ndx_params"], z, w, T)
        ax.plot(100 * k_n, 100 * v_n, color=NDX, lw=2, label="NDX (vol_fitter fit)")
        ax.plot(100 * k_g, 100 * v_g, color=GPIQ, lw=2, label="GPIQ (smile fitted to simulation)")
        ax.plot(100 * np.array(e["k"]), 100 * np.array(e["vol"]), "o", ms=3.5, color=GPIQ, alpha=0.55,
                mec="white", mew=0.5, label="GPIQ, simulated prices")
        ax.set_title(f"{e['expiry']}  (T = {T:.3f})", fontsize=10)
        ax.set_xlim(100 * k_n.min(), 100 * k_n.max())
        ax.grid(color=GRID, lw=0.8)
        ax.tick_params(colors=INK2, labelsize=8)
        for s in ax.spines.values():
            s.set_color("#c2c2c2")
    for ax in axes[-1]:
        ax.set_xlabel("ln(K / F), %", color=INK2, fontsize=9)
    for ax in axes[:, 0]:
        ax.set_ylabel("implied vol, %", color=INK2, fontsize=9)
    axes[0, 0].legend(fontsize=8, frameon=False, loc="upper right")
    fig.suptitle("GPIQ vs NDX smiles: test run (NDX 2026-12-19 snapshot, |z| <= 2.5)", fontsize=12)
    fig.tight_layout()
    fig.savefig(run / "gpiq_smiles.png", dpi=130)

    fig, ax = plt.subplots(figsize=(7, 4))
    T = [e["T"] for e in ex]
    ax.plot(T, [100 * e["ndx_params"][0] for e in ex], "-o", color=NDX, lw=2, ms=5, label="NDX")
    ax.plot(T, [100 * e["params"][0] for e in ex], "-o", color=GPIQ, lw=2, ms=5, label="GPIQ")
    for e in ex:
        ax.annotate(e["expiry"][2:7], (e["T"], 100 * e["params"][0]), textcoords="offset points", xytext=(0, -14),
                    ha="center", fontsize=7, color=INK2)
    ax.set_xlabel("T (business years)", color=INK2)
    ax.set_ylabel("ATM vol (sigma_atm), %", color=INK2)
    ax.grid(color=GRID, lw=0.8)
    ax.legend(frameon=False)
    ax.set_title("ATM term structure", fontsize=11)
    fig.tight_layout()
    fig.savefig(run / "gpiq_atm_term.png", dpi=130)
    print("written", run / "gpiq_smiles.png", run / "gpiq_atm_term.png")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
